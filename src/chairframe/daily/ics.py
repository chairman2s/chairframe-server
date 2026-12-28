"""iCalendar files (RFC 5545) as real calendars write them: what happens on a few days, and what is not certain.

    feed = read(data)                             bytes as they came, in any encoding
    feed.between(first, last, home)               the events on those days, and the doubts

Lines that cannot be read are skipped, but never silently when they matter: an event whose time is not certain
(an unknown time zone, a rule that is not understood) is left out and comes back as a Doubt, with its title.
"""

from __future__ import annotations

import html
import io
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from typing import Literal

from . import rules, zones

ONE_DAY = timedelta(days=1)
FARTHEST = timedelta(hours=14)  # how far from ours the clock can be anywhere
MOST_LETTERS = 500  # of a title or a place

# A small packed file can unfold into anything, so all that is kept has a limit; past one, a file is TooMuch. A busy
# family's calendar of ten years is about 2 MB and 5,000 events.
MOST_BYTES = 10 * 1024 * 1024
MOST_LINE = 64 * 1024
MOST_EVENTS = 50_000
MOST_PARTS = 50_000  # calendars, zones and parts of zones
MOST_LINES = 300_000  # that are kept
MOST_FOUND = 25_000  # on the days that are asked for
MOST_ZONES, MOST_IN_ZONE = 50, 500  # zones that calendars describe themselves; lines and dates in one
MOST_ZONE_NAME = 200
_NAME = re.compile(rb"([A-Za-z0-9-]+)[ \t]*(?=[;:])")
_PARAM = re.compile(r';\s*([A-Za-z0-9-]+)\s*=\s*("[^"]*"|[^;:"]*)')
_TZID = re.compile(r';\s*TZID\s*=\s*("[^"]*"|[^;]*)', re.I)
_WHEN = re.compile(
    r"^\s*(\d{4})-?(\d\d)-?(\d\d)(?:[T ]\s*(\d\d):?(\d\d)(?::?(\d\d))?(?:[.,]\d+)?\s*(Z|[+-]\d\d:?\d\d)?)?\s*$", re.I
)
_VALUES = re.compile(r":(?=\s*\d{4}-?\d\d-?\d\d)")  # a zone's name may have ":" in it, without quotes
_LENGTH = re.compile(r"^\s*([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?\s*$", re.I)
_ANY_DAY = re.compile(r"(?<!\d)(\d{4})-?(\d\d)-?(\d\d)(?!\d)")
_LINK = re.compile(r"\b(?:https?|tel|sip|msteams|zoommtg):\S+", re.I)
_MAIL = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+")
_BROKEN_UTF8 = re.compile("[ÃÂâ][\u0080-\u00bf\u2018-\u203a\u20ac\u0152-\u0192\u02c6\u02dc]")

_ONE = {  # kept once per event
    b"UID", b"SUMMARY", b"LOCATION", b"DTSTART", b"DTEND", b"DURATION", b"RECURRENCE-ID", b"STATUS", b"CLASS",
    b"SEQUENCE", b"DTSTAMP", b"LAST-MODIFIED", b"X-MICROSOFT-CDO-ALLDAYEVENT",
}  # fmt: skip
_MANY = {b"RRULE", b"EXRULE", b"RDATE", b"EXDATE", b"ATTENDEE"}
_DATED = {b"DTSTART", b"DTEND", b"DURATION", b"RECURRENCE-ID", b"RRULE", b"EXRULE", b"RDATE", b"EXDATE"}
_ZONE = {b"DTSTART", b"TZOFFSETFROM", b"TZOFFSETTO", b"RRULE", b"RDATE"}


class NotACalendar(ValueError):
    pass


@dataclass(slots=True)
class Event:
    """One time something happens. All day: dates, the end not included. Otherwise: times in the home zone."""

    title: str
    start: datetime | date
    end: datetime | date | None
    place: str = ""
    uid: str = ""
    private: bool = False
    repeats: bool = False
    leap: bool = False  # a yearly 29 February, shown on the 28th in this year: only right for a birthday

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)


@dataclass(frozen=True, slots=True)
class Doubt:
    """Something that may be on one of the days, but not certainly."""

    kind: Literal["time", "repeat", "broken"]
    title: str


@dataclass(slots=True)
class _When:
    """A date or a wall-clock time, and the zones it can be in (none: unknown)."""

    at: datetime
    zones: tuple[tzinfo, ...] = ()
    day: bool = False  # only a date

    def utc(self, at: datetime | None = None) -> datetime | None:
        """The instant, or None when it is not certain."""
        return _instant(at or self.at, self.zones)


def _instant(at: datetime, in_zones: tuple[tzinfo, ...]) -> datetime | None:
    found = {at.replace(tzinfo=z).astimezone(UTC) for z in in_zones}
    return found.pop() if len(found) == 1 else None


_Part = dict[bytes, list[bytes]]


@dataclass(slots=True)
class _Cal:
    """What a VCALENDAR says about itself."""

    encoding: str
    made: dict[tuple[object, ...], zones.Described | None]  # shared by all calendars in a file: many say the same
    zone: str = ""
    name: str = ""
    described: dict[str, list[_Part]] = field(default_factory=dict)
    known: dict[str, tuple[tzinfo, ...]] = field(default_factory=dict)

    def text(self, line: bytes) -> str:
        for encoding in ("utf-8", self.encoding, "cp1252"):
            try:
                return line.decode(encoding)
            except (UnicodeError, LookupError):
                continue
        return line.decode("latin-1")

    def find(self, tzid: str) -> tuple[tzinfo, ...]:
        if tzid not in self.known:
            names = zones.named(tzid) if len(tzid) <= MOST_ZONE_NAME else ()
            if len(names) != 1 and (own := self._own(tzid)):
                names = (own,)
            self.known[tzid] = names
        return self.known[tzid]

    def _own(self, tzid: str) -> zones.Described | None:
        parts = self.described.get(tzid)
        if not parts:
            return None
        key = tuple(tuple((k, *v) for k, v in p.items()) for p in parts)
        if key not in self.made:
            if len(self.made) >= MOST_ZONES:
                return None
            self.made[key] = self._make(tzid, parts)
        return self.made[key]

    def _make(self, tzid: str, described: list[_Part]) -> zones.Described | None:
        """The zone; None when any of it is not understood, since a zone half read gives wrong times."""
        parts, dates = [], 0
        if sum(len(v) for p in described for v in p.values()) > 5 * MOST_IN_ZONE:
            return None
        for lines in described:
            try:
                p = {k.decode(): [self.text(x) for x in v] for k, v in lines.items()}
                start = _WHEN.match(p["DTSTART"][0].rpartition(":")[2])
                part = zones.Part(_wall(start), _offset(p["TZOFFSETFROM"][0]), _offset(p["TZOFFSETTO"][0]))
                for text in p.get("RRULE", ()):
                    r = rules.parse(text.partition(":")[2])
                    if r.freq != "YEARLY":
                        return None
                    until = _WHEN.match(r.until or "")
                    end = _wall(until) if until else None
                    if end and until and (until[7] or "").upper() == "Z":
                        end += part.before
                    part.rules.append((r, end))
                for text in p.get("RDATE", ()):
                    values = text.rpartition(":")[2].split(",")
                    dates += len(values)
                    if dates > MOST_IN_ZONE:
                        return None
                    part.dates += [_wall(m) for v in values if (m := _WHEN.match(v))]
            except (KeyError, ValueError, TypeError, OverflowError):
                return None
            parts.append(part)
        return zones.Described(tzid, parts)


def _wall(m: re.Match[str] | None) -> datetime:
    """The wall-clock time as written; 24:00 is the next midnight."""
    if m is None:
        raise ValueError("no date")
    h, mi, s = int(m[4] or 0), int(m[5] or 0), min(int(m[6] or 0), 59)
    d = datetime(int(m[1]), int(m[2]), int(m[3]), 0 if h == 24 else h, mi, s)
    return d + ONE_DAY if h == 24 else d


def _offset(text: str) -> timedelta:
    m = re.match(r"^\s*([+-]?)(\d\d):?(\d\d):?(\d\d)?\s*$", text.partition(":")[2])
    if not m:
        raise ValueError("no offset")
    d = timedelta(hours=int(m[2]), minutes=int(m[3]), seconds=int(m[4] or 0))
    if d >= ONE_DAY:
        raise ValueError("no offset")
    return -d if m[1] == "-" else d


def _length(text: str) -> tuple[int, timedelta]:
    """Whole days (by the calendar) and the rest (by the clock)."""
    m = _LENGTH.match(text)
    if not m or not any(m.groups()[1:]):
        raise ValueError("no duration")
    days = int(m[2] or 0) * 7 + int(m[3] or 0)
    rest = timedelta(hours=int(m[4] or 0), minutes=int(m[5] or 0), seconds=int(m[6] or 0))
    return (0, timedelta(0)) if m[1] == "-" else (days, rest)


def text_of(value: str) -> str:
    """A text value as people wrote it, on one line."""
    out = re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], value[:MOST_LETTERS])
    if _BROKEN_UTF8.search(out):  # "LÃ¸rdag": read with the wrong encoding before it came here
        for wrong in ("cp1252", "latin-1"):
            try:
                out = out.encode(wrong).decode("utf-8")
                break
            except UnicodeError:
                continue
    if "&" in out:
        out = html.unescape(out)
    out = "".join(c if c.isprintable() or c in "\n\u200d" else " " if c.isspace() else "" for c in out)
    lines = [" ".join(x.split()) for x in out.split("\n")]
    return re.sub(r",(?:\s*,)+", ",", ", ".join(x for x in lines if x)).strip(" ,") if len(lines) > 1 else lines[0]


@dataclass(slots=True)
class _Item:
    """One VEVENT."""

    cal: _Cal
    raw: dict[bytes, bytes]  # as they came: letters take less room so than as text
    many: dict[bytes, list[bytes]]
    number: int
    lost: bool = False  # a line with dates was too long to keep
    uid: str = ""
    seq: int = 0
    stamp: str = ""
    start: _When | None = None
    end: _When | None = None
    length: tuple[int, timedelta] | None = None
    rid: _When | None = None
    onward: bool = False  # RECURRENCE-ID;RANGE=THISANDFUTURE

    def line(self, name: bytes) -> str:
        return self.cal.text(self.raw.get(name, b""))

    def value(self, name: bytes) -> str:
        return _value(self.line(name)) if name in self.raw else ""

    def lines(self, name: bytes) -> Iterator[str]:
        return map(self.cal.text, self.many.get(name, ()))

    @property
    def title(self) -> str:
        return text_of(self.value(b"SUMMARY"))

    @property
    def cancelled(self) -> bool:
        return self.value(b"STATUS").strip().upper() in ("CANCELLED", "CANCELED")


def _value(line: str) -> str:
    """The value of a line kept from after its name: past the parameters, which may have ":" in quotes."""
    pos = 0
    while m := _PARAM.match(line, pos):
        pos = m.end()
    return line[line.find(":", pos) + 1 :]


@dataclass(slots=True)
class Feed:
    items: list[_Item]
    name: str = ""  # what the calendar calls itself
    zone: str = ""
    whole: bool = True  # False: the file stops in the middle
    owner: str = ""  # the address of the person whose calendar it is, when that is clear
    all_private: bool = False

    def between(
        self,
        first: date,
        last: date,
        home: tzinfo,
        work: rules.Work | None = None,
        owner: str = "",
        only_days: bool = False,
    ) -> tuple[list[Event], list[Doubt]]:
        """What happens from the first to the last day (both included), and what perhaps does. `owner`: whose calendar
        it is; what they declined is left out. `only_days`: only events that begin at a midnight."""
        look = _Look(self, first, last, home, work or rules.Work(), (owner or self.owner).lower())
        look.only_days = only_days
        return look.all()


def read(data: bytes, charset: str = "", work: rules.Work | None = None) -> Feed:
    """The calendar in these bytes, or NotACalendar; TooMuch when it is too big, or takes longer than `work` has."""
    if len(data) > MOST_BYTES:
        raise rules.TooMuch
    work = work or rules.Work()
    plain = not charset or charset.lower().replace("-", "") in ("utf8", "usascii", "ascii")
    encoding, made = "cp1252" if plain else charset, {}
    items: list[_Item] = []
    name_said = zone_said = ""
    cal = _Cal(encoding, made)
    any_cal = False
    raw: dict[bytes, bytes] | None = None
    many: dict[bytes, list[bytes]] = {}
    lost = False
    inside = b""  # a part within an event (VALARM), skipped
    zone: list[_Part] | None = None
    part: _Part | None = None
    zone_id, seen, whole = "", False, False
    parts = kept = 0

    def finish() -> None:
        nonlocal raw, many, lost
        if raw is not None:
            if len(items) >= MOST_EVENTS:
                raise rules.TooMuch
            items.append(_Item(cal, raw, many, len(items), lost))
        raw, many, lost = None, {}, False

    for line, cut in _lines(data, work):
        m = _NAME.match(line)
        if m is None:
            continue
        name = m[1].upper()
        if name in (b"BEGIN", b"END"):
            what = cal.text(line[m.end() :]).lstrip(";: ").strip().upper().encode("ascii", "replace")
            begin = name == b"BEGIN"
            if what == b"VEVENT":
                finish()
                inside = b""
                seen = True
                if begin:
                    raw = {}
                continue
            parts += begin
            if parts > MOST_PARTS:
                raise rules.TooMuch
            if what == b"VCALENDAR":
                finish()
                inside, seen, whole = b"", True, not begin
                if begin:
                    name_said, zone_said = name_said or cal.name, zone_said or cal.zone
                    cal, any_cal = _Cal(encoding, made), True
            elif raw is not None:
                inside = what if begin else b""
            elif what == b"VTIMEZONE":
                if begin:
                    zone, zone_id, part = [], "", None
                else:
                    if zone and zone_id:
                        cal.described[zone_id] = zone
                    zone = None
            elif what in (b"STANDARD", b"DAYLIGHT") and zone is not None:
                part = None
                if begin:
                    part = {}
                    zone.append(part)
        elif raw is not None:
            if inside:
                continue
            if name in _ONE:
                old = raw.get(name)
                if old is not None and _value(cal.text(old)).strip():
                    continue
                raw[name] = line[m.end() :]
            elif name in _MANY:
                many.setdefault(name, []).append(line[m.end() :])
            else:
                continue
            kept += 1
            lost = lost or (cut and name in _DATED)
        elif zone is not None:
            if part is not None and name in _ZONE:
                part.setdefault(name, []).append(line[m.end() :])
                kept += 1
            elif name == b"TZID":
                zone_id = _value(cal.text(line[m.end() :])).strip().strip('"')
        elif name == b"X-WR-TIMEZONE":
            cal.zone = _value(cal.text(line[m.end() :])).strip()[:MOST_ZONE_NAME]
        elif name == b"X-WR-CALNAME" and not cal.name:
            cal.name = text_of(_value(cal.text(line[m.end() :])))
        if kept > MOST_LINES:
            raise rules.TooMuch
    if whole or not any_cal:
        finish()  # otherwise the file stops in the middle of this event, and what is there can be wrong
    if not seen:
        raise NotACalendar
    for it in items:
        work.tick()
        _ready(it)
    feed = Feed(items, name_said or cal.name, zone_said or cal.zone, whole)
    feed.owner = _owner(feed)
    marked = sum(_private(it) for it in items)
    feed.all_private = marked > 3 and marked == len(items)  # the program marks them all: it says nothing
    return feed


def _lines(data: bytes, work: rules.Work) -> Iterator[tuple[bytes, bool]]:
    """The lines one by one, and whether the end of one is missing. Unfolded before decoding: a fold can fall in the
    middle of a letter."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        data = data.decode("utf-16", "replace").encode()
    elif data[:200].count(0) > 20:
        data = data.decode("utf-16-le" if data[1:2] == b"\0" else "utf-16-be", "replace").encode()
    data = data.removeprefix(b"\xef\xbb\xbf").lstrip()
    if data.count(b"\r") != data.count(b"\r\n"):
        data = data.replace(b"\r", b"\n")
    zeros = b"\0" in data
    line, cut = bytearray(), False
    for n, piece in enumerate(io.BytesIO(data)):
        if not n % 1000:
            work.tick(1000)
        piece = piece.rstrip(b"\r\n")
        if not piece:
            continue
        if piece[0] in b" \t" and line:
            room = MOST_LINE - len(line)
            cut = cut or len(piece) - 1 > room
            line += piece[1 : room + 1]
            continue
        if line:
            yield bytes(line.replace(b"\0", b"") if zeros else line), cut
        line, cut = bytearray(piece[:MOST_LINE]), len(piece) > MOST_LINE
    if line:
        yield bytes(line.replace(b"\0", b"") if zeros else line), cut


def _when(line: str, cal: _Cal) -> _When:
    """The date or time on a line, or ValueError."""
    params, value = _dates(line)
    return _one_when(value, params, cal)


def _dates(line: str) -> tuple[str, str]:
    """The parameters and the dates on a line."""
    m = _VALUES.search(line)
    if m:
        return line[: m.start()], line[m.end() :]
    params, _, value = line.rpartition(":")
    return params, value


def _one_when(value: str, params: str, cal: _Cal) -> _When:
    m = _WHEN.match(value)
    at = _wall(m)
    assert m
    if m[4] is None or re.search(r";\s*VALUE\s*=\s*\"?DATE\"?\s*(;|$)", params, re.I):
        return _When(at.replace(hour=0, minute=0, second=0), day=True)
    if m[7]:
        if m[7] in "zZ":
            return _When(at, (UTC,))
        off = timedelta(hours=int(m[7][1:3]), minutes=int(m[7][-2:]))
        return _When(at, (timezone(-off if m[7][0] == "-" else off),))
    t = _TZID.search(params)
    tzid = t[1].strip().strip('"').strip() if t else ""
    if tzid:
        return _When(at, cal.find(tzid))
    # a floating time: the clock on the wall here, unless the calendar says that it is about another place
    return _When(at, (_HERE, *(cal.find(cal.zone) if cal.zone else ())))


class _Here(tzinfo):
    """Stands for the home zone until it is known."""


_HERE = _Here()


def _ready(it: _Item) -> None:
    """Reads the dates of an event; what cannot be read stays None."""
    raw = it.raw
    it.uid = it.value(b"UID").strip()
    seq = it.value(b"SEQUENCE").strip()
    it.seq = int(seq) if seq.isdecimal() and len(seq) < 12 else 0
    it.stamp = (it.value(b"LAST-MODIFIED") or it.value(b"DTSTAMP")).strip()
    try:
        it.start = None if it.lost else _when(it.line(b"DTSTART"), it.cal)
    except (ValueError, OverflowError):
        it.start = None
    if b"RECURRENCE-ID" in raw:
        line = it.line(b"RECURRENCE-ID")
        try:
            it.rid = _when(line, it.cal)
            it.onward = "THISANDFUTURE" in line.upper()
        except (ValueError, OverflowError):
            it.rid = it.start
    if it.start is None:
        return
    try:
        if b"DTEND" in raw:
            it.end = _when(it.line(b"DTEND"), it.cal)
        elif b"DURATION" in raw:
            it.length = _length(it.value(b"DURATION"))
    except (ValueError, OverflowError):
        pass  # the start is certain, and that is what matters
    whole = it.value(b"X-MICROSOFT-CDO-ALLDAYEVENT").strip().upper() == "TRUE"
    if whole and not it.start.day and it.start.at.time() == datetime.min.time() and it.rid is None:
        it.start = _When(it.start.at, day=True)
        if it.end:
            it.end = _When(it.end.at, day=True)
    for name in (b"UID", b"SEQUENCE", b"DTSTAMP", b"LAST-MODIFIED", b"DTSTART", b"DTEND", b"DURATION"):
        raw.pop(name, None)


def _private(it: _Item) -> bool:
    return it.value(b"CLASS").strip().upper() in ("PRIVATE", "CONFIDENTIAL")


def _people(it: _Item) -> Iterable[tuple[str, bool]]:
    """Who is invited, and whether they said no."""
    for line in it.lines(b"ATTENDEE"):
        if m := _MAIL.search(_value(line)[:400]):
            yield m[0].lower(), bool(re.search(r";\s*PARTSTAT\s*=\s*\"?DECLINED", line, re.I))


def _owner(feed: Feed) -> str:
    """Whose calendar this is: its name when that is an address, or the one who is invited to everything in it."""
    if m := _MAIL.fullmatch(feed.name.strip()):
        return m[0].lower()
    everywhere: set[str] = set()
    asked = 0
    for it in feed.items:
        if people := {who for who, _ in _people(it)}:
            asked += 1
            everywhere = everywhere & people if asked > 1 else people
    return min(everywhere) if asked >= 3 and len(everywhere) == 1 else ""


class _Look:
    """One question to a calendar: what is there from the first to the last day."""

    def __init__(self, feed: Feed, first: date, last: date, home: tzinfo, work: rules.Work, owner: str) -> None:
        self.feed, self.first, self.last, self.home, self.work, self.owner = feed, first, last, home, work, owner
        self.lo = datetime(first.year, first.month, first.day)
        self.hi = datetime(last.year, last.month, last.day) + ONE_DAY
        self.lo_utc = self.lo.replace(tzinfo=home).astimezone(UTC)
        self.hi_utc = self.hi.replace(tzinfo=home).astimezone(UTC)
        self.events: list[Event] = []
        self.doubts: dict[Doubt, None] = {}
        self.only_days = False
        self._texts: tuple[tuple[int, int], str, str, bool] | None = None  # of the last event, for its next time

    def all(self) -> tuple[list[Event], list[Doubt]]:
        groups: dict[str, list[_Item]] = {}
        for it in self.feed.items:
            if it.start is None:
                if not it.cancelled and self._perhaps(it):
                    self.doubt("broken", it)
                if it.rid is None and not it.cancelled:
                    continue  # otherwise it still says that a time was called off or moved
            groups.setdefault(it.uid or f"\0{it.number}", []).append(it)
        for items in groups.values():
            self.work.begin()
            try:
                self._group(items)
            except (ValueError, ArithmeticError):
                self.doubt("broken", items[0])
        return self.events, list(self.doubts)

    def doubt(self, kind: Literal["time", "repeat", "broken"], it: _Item) -> None:
        hidden = _private(it) and not self.feed.all_private
        self.doubts[Doubt(kind, "" if hidden else it.title)] = None

    def _perhaps(self, it: _Item) -> bool:
        """Whether an event without a readable start can be on these days: yes, unless its dates say otherwise."""
        if it.lost:
            return True
        days = []
        for y, m, d in _ANY_DAY.findall(it.line(b"DTSTART") or it.line(b"DTEND")):
            try:
                days.append(date(int(y), int(m), int(d)))
            except ValueError:
                continue
        if not days or it.many.get(b"RRULE"):
            return True
        return any(self.first - ONE_DAY <= d <= self.last + ONE_DAY for d in days)

    # ---- one event with all its versions ----

    def _group(self, items: list[_Item]) -> None:
        single = [it for it in items if it.rid is not None]
        masters = self._latest_masters([it for it in items if it.rid is None])
        changed: dict[tuple[bool, datetime], _Item] = {}
        for it in single:
            self.work.tick()
            assert it.rid
            key = (it.rid.day, self._key(it.rid))
            old = changed.get(key)
            if old is None or (it.seq, it.stamp) >= (old.seq, old.stamp):
                changed[key] = it
        gone = max((m.seq for m in masters if m.cancelled), default=-1)
        for it in changed.values():
            self.work.tick()
            if it.start is None or it.cancelled or it.seq <= gone:
                continue
            self._one(it, it, it.start.at, parent=masters[0] if masters else None)
        new = list(changed.values())
        for m in masters:
            if m.cancelled:
                continue
            self.work.begin()
            try:
                self._series(m, new)
            except (ValueError, ArithmeticError):
                self.doubt("broken", m)

    def _latest_masters(self, items: list[_Item]) -> list[_Item]:
        """The newest version. Programs that give every event the same UID get all of them."""
        if len(items) < 2:
            return items
        newest = max(it.seq for it in items)
        out: dict[tuple[object, ...], _Item] = {}
        for it in items:
            self.work.tick()
            if it.seq == newest:
                key = (it.start and (it.start.at, it.start.zones), it.title)
                if key not in out or it.stamp >= out[key].stamp:
                    out[key] = it
        return list(out.values())

    def _zones(self, w: _When) -> tuple[tzinfo, ...]:
        return tuple(self.home if z is _HERE else z for z in w.zones)

    def _key(self, w: _When) -> datetime:
        """The instant, for comparing; the plain time when that is all there is."""
        if w.day:
            return w.at
        at = _instant(w.at, self._zones(w)[:1])
        return at.replace(tzinfo=None) if at else w.at

    def _local(self, w: _When, zone: tzinfo | None) -> datetime:
        """A time as the clock shows it in the event's zone."""
        own = self._zones(w)
        if w.day or not own or zone is None or _HERE in w.zones:
            return w.at
        return w.at.replace(tzinfo=own[0]).astimezone(zone).replace(tzinfo=None)

    def _until(self, r: rules.Rule, start: _When, zone: tzinfo | None, cal: _Cal) -> datetime | None:
        if r.until is None:
            return None
        w = _one_when(r.until, "", cal)
        if w.day:
            return w.at + ONE_DAY - timedelta(seconds=1)
        if start.day:  # the last day of an all-day series, written as an instant: midnight here, or in UTC
            here = self._local(w, self.home)
            return here if here.time() == datetime.min.time() else w.at
        return self._local(w, zone)

    def _series(self, m: _Item, changed: list[_Item]) -> None:
        start = m.start
        assert start
        if self.only_days and not start.day and start.at.minute:
            return
        own = self._zones(start)
        zone = own[0] if own else None
        self.work.spend(len(changed))
        span = self._span(m)
        later = sorted((c for c in changed if c.onward and c.start and not c.cancelled), key=lambda c: self._key(c.rid))  # type: ignore[arg-type]
        moves = [self._move(c, zone) for c in later]
        if not start.day and zone is not None:
            lo = self.lo_utc.astimezone(zone).replace(tzinfo=None)
            hi = self.hi_utc.astimezone(zone).replace(tzinfo=None)
        else:
            lo, hi = self.lo, self.hi
        room = max(map(abs, moves), default=timedelta(0)) + ONE_DAY
        lo, hi = lo - span - room, hi + room
        times: dict[datetime, tuple[_When | None, tuple[int, timedelta] | None]] = {}
        if lo <= start.at <= hi:
            times[start.at] = (None, None)
        texts = [v for x in m.lines(b"RRULE") if (v := _value(x)).strip()]
        try:
            for text in texts:
                self.work.spend(20)
                r = rules.parse(text)
                for t in rules.expand(r, start.at, lo, hi, self._until(r, start, zone, m.cal), self.work):
                    times.setdefault(t, (None, None))
        except ValueError:
            if start.at <= hi:
                self.doubt("repeat", m)
        self._extra_dates(m, zone, times, lo, hi)
        if texts or times.keys() - {start.at}:
            self._without(m, changed, zone, times, lo, hi)
        else:
            for c in changed:  # an event that was moved, but whose series is gone
                if c.rid and self._local(c.rid, zone) == start.at:
                    times.pop(start.at, None)
        repeats = bool(texts or m.many.get(b"RDATE"))
        since = [self._local(c.rid, zone) for c in later]  # type: ignore[arg-type]
        for t, (end, length) in sorted(times.items()):
            self.work.spend(5 + len(later) // 10)
            it, at = m, t
            for c, a, move in zip(later, since, moves, strict=True):
                if t >= a:
                    it, at = c, t + move
            self._one(it, m if it is m else it, at, end=end, length=length, repeats=repeats, parent=m)
        self._leap(m, texts)

    def _move(self, c: _Item, zone: tzinfo | None) -> timedelta:
        assert c.start and c.rid
        return self._local(c.start, zone) - self._local(c.rid, zone)

    def _span(self, m: _Item) -> timedelta:
        assert m.start
        if m.length:
            return timedelta(days=m.length[0]) + m.length[1] + ONE_DAY
        if m.end:
            return max(timedelta(0), m.end.at - m.start.at) + ONE_DAY
        return ONE_DAY

    def _extra_dates(self, m, zone, times, lo, hi) -> None:
        for line in m.lines(b"RDATE"):
            params, values = _dates(line)
            for v in values.split(","):
                first, _, second = v.partition("/")
                self.work.spend(3)
                if not first.strip():
                    continue
                try:
                    w = _one_when(first, params, m.cal)
                    end = length = None
                    if second.strip():
                        if second.strip().upper().startswith(("P", "+P")):
                            length = _length(second)
                        else:
                            end = _one_when(second, params, m.cal)
                            end = _When(self._local(end, zone), m.start.zones)
                except ValueError:
                    self.doubt("repeat", m)
                    continue
                at = self._local(w, zone)
                if w.day and not m.start.day:
                    at = datetime.combine(at.date(), m.start.at.time())
                if lo <= at <= hi:
                    times[at] = (end, length)

    def _without(self, m, changed, zone, times, lo, hi) -> None:
        """Takes out the times that are called off, and those that a changed event replaces."""
        away: list[_When] = [c.rid for c in changed]  # what comes instead is an event of its own
        if ends := [self._local(c.rid, zone) for c in changed if c.onward and c.cancelled]:
            for t in [t for t in times if t >= min(ends)]:
                del times[t]
        for line in m.lines(b"EXDATE"):
            params, values = _dates(line)
            for v in values.split(","):
                self.work.spend(3)
                if not v.strip():
                    continue
                try:
                    away.append(_one_when(v, params, m.cal))
                except ValueError:
                    self.doubt("repeat", m)
        for line in m.lines(b"EXRULE"):
            self.work.spend(20)
            try:
                r = rules.parse(_value(line))
                until = self._until(r, m.start, zone, m.cal)
                for t in rules.expand(r, m.start.at, lo, hi, until, self.work):
                    times.pop(t, None)
            except ValueError:
                self.doubt("repeat", m)
        on_day: dict[date, list[datetime]] = {}
        for t in times:
            on_day.setdefault(t.date(), []).append(t)
        for w in away:
            at = self._local(w, zone)
            if times.pop(at, None) is not None:
                continue
            day = None
            if m.start.day:
                day = w.at.date()
                if not w.day:  # midnight here, written in UTC
                    here = self._local(w, self.home)
                    day = here.date() if here.time() == datetime.min.time() else day
            elif w.day or w.at.time() == datetime.min.time():  # only the day is meant
                day = w.at.date()
            for t in on_day.pop(day, ()) if day else ():
                times.pop(t, None)

    def _leap(self, m: _Item, texts: list[str]) -> None:
        """A yearly 29 February: on the 28th in other years, for birthdays."""
        s = m.start
        assert s
        if not (s.day and len(texts) == 1 and (s.at.month, s.at.day) == (2, 29)):
            return
        try:
            r = rules.parse(texts[0])
        except ValueError:
            return
        if r.freq != "YEARLY" or r.interval != 1 or r.byday or r.bysetpos or r.byyearday or r.byweekno:
            return
        for year in range(max(self.first.year, s.at.year), self.last.year + 1):
            d = date(year, 2, 28)
            if self.first <= d <= self.last and (d + ONE_DAY).month == 3:
                self._found(Event(self._title(m, None), d, d + ONE_DAY, "", m.uid, repeats=True, leap=True))

    # ---- one time it happens ----

    def _found(self, made: Event) -> None:
        if self.only_days and isinstance(made.start, datetime) and (made.start.hour, made.start.minute) != (0, 0):
            return
        if len(self.events) >= MOST_FOUND:
            raise rules.TooMuch
        self.events.append(made)

    def _title(self, it: _Item, parent: _Item | None) -> str:
        return it.title or (parent.title if parent else "")

    def _one(self, it: _Item, shape: _Item, at: datetime, *, end: _When | None = None,
             length: tuple[int, timedelta] | None = None, repeats: bool = False, parent: _Item | None = None
             ) -> None:  # fmt: skip
        """Adds the event at this time, when it is on one of the days."""
        s = shape.start
        assert s
        if self.owner and any(no and who == self.owner for who, no in _people(it)):
            return
        if end is None and length is None:
            end, length = shape.end, shape.length
            if end is not None:
                end = replace(end, at=end.at + (at - s.at))
        key = (it.number, parent.number if parent else -1)
        if self._texts is None or self._texts[0] != key:
            place = _LINK.sub("", text_of(it.value(b"LOCATION"))).strip(" ,;:-")
            private = not self.feed.all_private and (_private(it) or (parent is not None and _private(parent)))
            self._texts = (key, self._title(it, parent), place, private)
        _, title, place, private = self._texts
        made = Event(title, at, None, place, it.uid, private, repeats)
        if s.day:
            first = at.date()
            if end is not None:
                last = end.at.date() + (ONE_DAY if end.at.time() != datetime.min.time() else timedelta(0))
            else:
                last = first + timedelta(days=length[0] if length else 1)
            made.start, made.end = first, max(last, first + ONE_DAY)
            if made.start <= self.last and made.end > self.first:
                self._found(made)
            return
        own = self._zones(s)
        begins = _instant(at, own)
        if begins is None:
            could = [at.replace(tzinfo=z).astimezone(UTC) for z in own]
            if any(self.lo_utc <= t < self.hi_utc for t in could) or (
                not own and self.lo - FARTHEST <= at < self.hi + FARTHEST
            ):
                self.doubt("time", it if it.title else parent or it)
            return
        ends = None
        if end is not None and not end.day:
            ends = _instant(end.at, self._zones(end))
        elif length is not None:
            ends = _instant(at + timedelta(days=length[0]), own)
            ends = ends + length[1] if ends else None
        if ends is not None and ends <= begins:
            ends = None
        if begins >= self.hi_utc or (ends or begins) < self.lo_utc or (ends is not None and ends <= self.lo_utc):
            return
        made.start = begins.astimezone(self.home)
        made.end = ends.astimezone(self.home) if ends else None
        self._found(made)
