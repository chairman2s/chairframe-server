"""Time zones as calendars write them: IANA names, Windows and Outlook names, short names, offsets, and zones that
a calendar describes itself (VTIMEZONE).

named() gives every zone a name can mean. When they disagree about a time, the time is not known, and the page says
so instead of guessing.
"""

from __future__ import annotations

import os
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from functools import cache, lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

from . import rules

# Windows' names and the zones they stand for: Unicode CLDR, windowsZones.xml, territory 001 (Unicode License v3).
_WINDOWS = (
    "AUS Central Standard Time=Australia/Darwin;AUS Eastern Standard Time=Australia/Sydney;"
    "Afghanistan Standard Time=Asia/Kabul;Alaskan Standard Time=America/Anchorage;"
    "Alberta Standard Time=America/Edmonton;Aleutian Standard Time=America/Adak;Altai Standard Time=Asia/Barnaul;"
    "Arab Standard Time=Asia/Riyadh;Arabian Standard Time=Asia/Dubai;Arabic Standard Time=Asia/Baghdad;"
    "Argentina Standard Time=America/Buenos_Aires;Astrakhan Standard Time=Europe/Astrakhan;"
    "Atlantic Standard Time=America/Halifax;Aus Central W. Standard Time=Australia/Eucla;"
    "Azerbaijan Standard Time=Asia/Baku;Azores Standard Time=Atlantic/Azores;Bahia Standard Time=America/Bahia;"
    "Bangladesh Standard Time=Asia/Dhaka;Belarus Standard Time=Europe/Minsk;"
    "Bougainville Standard Time=Pacific/Bougainville;British Columbia Standard Time=America/Vancouver;"
    "Canada Central Standard Time=America/Regina;Cape Verde Standard Time=Atlantic/Cape_Verde;"
    "Caucasus Standard Time=Asia/Yerevan;Cen. Australia Standard Time=Australia/Adelaide;"
    "Central America Standard Time=America/Guatemala;Central Asia Standard Time=Asia/Bishkek;"
    "Central Brazilian Standard Time=America/Cuiaba;Central Europe Standard Time=Europe/Budapest;"
    "Central European Standard Time=Europe/Warsaw;Central Pacific Standard Time=Pacific/Guadalcanal;"
    "Central Standard Time=America/Chicago;Central Standard Time (Mexico)=America/Mexico_City;"
    "Chatham Islands Standard Time=Pacific/Chatham;China Standard Time=Asia/Shanghai;"
    "Cuba Standard Time=America/Havana;Dateline Standard Time=Etc/GMT+12;E. Africa Standard Time=Africa/Nairobi;"
    "E. Australia Standard Time=Australia/Brisbane;E. Europe Standard Time=Europe/Chisinau;"
    "E. South America Standard Time=America/Sao_Paulo;Easter Island Standard Time=Pacific/Easter;"
    "Eastern Standard Time=America/New_York;Eastern Standard Time (Mexico)=America/Cancun;"
    "Egypt Standard Time=Africa/Cairo;Ekaterinburg Standard Time=Asia/Yekaterinburg;FLE Standard Time=Europe/Kiev;"
    "Fiji Standard Time=Pacific/Fiji;GMT Standard Time=Europe/London;GTB Standard Time=Europe/Bucharest;"
    "Georgian Standard Time=Asia/Tbilisi;Greenland Standard Time=America/Godthab;"
    "Greenwich Standard Time=Atlantic/Reykjavik;Haiti Standard Time=America/Port-au-Prince;"
    "Hawaiian Standard Time=Pacific/Honolulu;India Standard Time=Asia/Calcutta;Iran Standard Time=Asia/Tehran;"
    "Israel Standard Time=Asia/Jerusalem;Jordan Standard Time=Asia/Amman;"
    "Kaliningrad Standard Time=Europe/Kaliningrad;Korea Standard Time=Asia/Seoul;"
    "Libya Standard Time=Africa/Tripoli;Line Islands Standard Time=Pacific/Kiritimati;"
    "Lord Howe Standard Time=Australia/Lord_Howe;Magadan Standard Time=Asia/Magadan;"
    "Magallanes Standard Time=America/Punta_Arenas;Manitoba Standard Time=America/Winnipeg;"
    "Marquesas Standard Time=Pacific/Marquesas;Mauritius Standard Time=Indian/Mauritius;"
    "Middle East Standard Time=Asia/Beirut;Montevideo Standard Time=America/Montevideo;"
    "Morocco Standard Time=Africa/Casablanca;Mountain Standard Time=America/Denver;"
    "Mountain Standard Time (Mexico)=America/Mazatlan;Myanmar Standard Time=Asia/Rangoon;"
    "N. Central Asia Standard Time=Asia/Novosibirsk;Namibia Standard Time=Africa/Windhoek;"
    "Nepal Standard Time=Asia/Katmandu;New Zealand Standard Time=Pacific/Auckland;"
    "Newfoundland Standard Time=America/St_Johns;Norfolk Standard Time=Pacific/Norfolk;"
    "North Asia East Standard Time=Asia/Irkutsk;North Asia Standard Time=Asia/Krasnoyarsk;"
    "North Korea Standard Time=Asia/Pyongyang;Omsk Standard Time=Asia/Omsk;"
    "Pacific SA Standard Time=America/Santiago;Pacific Standard Time=America/Los_Angeles;"
    "Pacific Standard Time (Mexico)=America/Tijuana;Pakistan Standard Time=Asia/Karachi;"
    "Paraguay Standard Time=America/Asuncion;Qyzylorda Standard Time=Asia/Qyzylorda;"
    "Romance Standard Time=Europe/Paris;Russia Time Zone 10=Asia/Srednekolymsk;Russia Time Zone 11=Asia/Kamchatka;"
    "Russia Time Zone 3=Europe/Samara;Russian Standard Time=Europe/Moscow;SA Eastern Standard Time=America/Cayenne;"
    "SA Pacific Standard Time=America/Bogota;SA Western Standard Time=America/La_Paz;"
    "SE Asia Standard Time=Asia/Bangkok;Saint Pierre Standard Time=America/Miquelon;"
    "Sakhalin Standard Time=Asia/Sakhalin;Samoa Standard Time=Pacific/Apia;Sao Tome Standard Time=Africa/Sao_Tome;"
    "Saratov Standard Time=Europe/Saratov;Singapore Standard Time=Asia/Singapore;"
    "South Africa Standard Time=Africa/Johannesburg;South Sudan Standard Time=Africa/Juba;"
    "Sri Lanka Standard Time=Asia/Colombo;Sudan Standard Time=Africa/Khartoum;Syria Standard Time=Asia/Damascus;"
    "Taipei Standard Time=Asia/Taipei;Tasmania Standard Time=Australia/Hobart;"
    "Tocantins Standard Time=America/Araguaina;Tokyo Standard Time=Asia/Tokyo;Tomsk Standard Time=Asia/Tomsk;"
    "Tonga Standard Time=Pacific/Tongatapu;Transbaikal Standard Time=Asia/Chita;"
    "Turkey Standard Time=Europe/Istanbul;Turks And Caicos Standard Time=America/Grand_Turk;"
    "US Eastern Standard Time=America/Indianapolis;US Mountain Standard Time=America/Phoenix;UTC=Etc/UTC;"
    "UTC+12=Etc/GMT-12;UTC+13=Etc/GMT-13;UTC-02=Etc/GMT+2;UTC-08=Etc/GMT+8;UTC-09=Etc/GMT+9;UTC-11=Etc/GMT+11;"
    "Ulaanbaatar Standard Time=Asia/Ulaanbaatar;Venezuela Standard Time=America/Caracas;"
    "Vladivostok Standard Time=Asia/Vladivostok;Volgograd Standard Time=Europe/Volgograd;"
    "W. Australia Standard Time=Australia/Perth;W. Central Africa Standard Time=Africa/Lagos;"
    "W. Europe Standard Time=Europe/Berlin;W. Mongolia Standard Time=Asia/Hovd;"
    "West Asia Standard Time=Asia/Tashkent;West Bank Standard Time=Asia/Hebron;"
    "West Pacific Standard Time=Pacific/Port_Moresby;Yakutsk Standard Time=Asia/Yakutsk;"
    "Yukon Standard Time=America/Whitehorse"
)
# Short names that mean one thing in summer and another in winter, or belong to more than one part of the world.
_SHORT = {
    "UTC": ("UTC",), "GMT": ("UTC",), "Z": ("UTC",), "ZULU": ("UTC",), "WET": ("Europe/Lisbon",),
    "WEST": ("Europe/Lisbon",), "CET": ("Europe/Oslo",), "CEST": ("Europe/Oslo",), "MET": ("Europe/Oslo",),
    "MEZ": ("Europe/Oslo",), "MESZ": ("Europe/Oslo",), "EET": ("Europe/Helsinki",), "EEST": ("Europe/Helsinki",),
    "BST": ("Europe/London", "Etc/GMT-1"), "EST": ("America/New_York", "Etc/GMT+5"),
    "EDT": ("America/New_York", "Etc/GMT+4"), "CST": ("America/Chicago", "Etc/GMT+6", "Asia/Shanghai"),
    "CDT": ("America/Chicago", "Etc/GMT+5"), "MST": ("America/Denver", "Etc/GMT+7"),
    "MDT": ("America/Denver", "Etc/GMT+6"), "PST": ("America/Los_Angeles", "Etc/GMT+8", "Asia/Manila"),
    "PDT": ("America/Los_Angeles", "Etc/GMT+7"), "IST": ("Asia/Kolkata", "Europe/Dublin", "Asia/Jerusalem"),
}  # fmt: skip
MOST_SHIFTS = 2000  # kept for one zone; real ones have two a year
_OFFSET = re.compile(r"^(?:UTC|GMT)?\s*([+-])(\d{1,2})(?:[:.]?(\d\d))?$", re.I)
_SAID = re.compile(r"^\((?:UTC|GMT)\s*(?:([+-])(\d{1,2})[:.](\d\d))?\)\s*(.*)$", re.I)


@cache
def _windows() -> dict[str, str]:
    return {k.lower(): v for k, _, v in (row.partition("=") for row in _WINDOWS.split(";"))}


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[\s_-]+", "_", text.strip().lower())


@cache
def _iana() -> dict[str, str]:
    return {_plain(n): n for n in sorted(available_timezones())}


@cache
def _cities() -> dict[str, tuple[str, ...]]:
    out: dict[str, list[str]] = {}
    for n in available_timezones():
        if "/" in n and not n.startswith(("Etc/", "SystemV/", "US/", "posix/", "right/")):
            out.setdefault(_plain(n.rsplit("/", 1)[1]), []).append(n)
    return {k: tuple(sorted(v)) for k, v in out.items()}


def _fixed(sign: str, hours: str, minutes: str | None) -> tzinfo | None:
    d = timedelta(hours=int(hours), minutes=int(minutes or 0))
    return timezone(-d if sign == "-" else d) if d <= timedelta(hours=14) else None


def _one(name: str) -> str | None:
    """The IANA name in it, also behind a maker's prefix: /citadel.org/20211207_1/Europe/Oslo, Europe-Oslo."""
    known = _iana()
    if (key := _plain(name)) in known and "/" in known[key]:
        return known[key]
    parts = [p for p in name.split("/") if p]
    for n in (3, 2):
        if len(parts) > n and (key := _plain("/".join(parts[-n:]))) in known:
            return known[key]
    first, _, rest = name.partition("-")
    if rest and "/" not in name and (key := _plain(f"{first}/{rest}")) in known:
        return known[key]
    return None


@lru_cache(4096)
def named(tzid: str) -> tuple[tzinfo, ...]:
    """Every zone this name can mean, the likeliest first; empty when nothing is known about it."""
    name = tzid.strip().strip("\"'").strip()
    if found := _one(name):
        return (ZoneInfo(found),)
    if found := _windows().get(name.lower().replace("daylight time", "standard time")):
        return (ZoneInfo(found),)
    if found := _SHORT.get(name.upper()):
        return tuple(ZoneInfo(n) for n in found)
    if name.lower() in ("tzone://microsoft/utc", "coordinated universal time", "greenwich mean time"):
        return (ZoneInfo("UTC"),)
    if m := _OFFSET.match(name):
        z = _fixed(m[1], m[2], m[3])
        return (z,) if z else ()
    if m := _SAID.match(name):  # "(UTC+01:00) Amsterdam, Berlin, Bern, Rome, Stockholm, Vienna"
        base = _fixed(m[1] or "+", m[2] or "0", m[3])
        if not m[4] or "universal" in m[4].lower():
            return (base,) if base else ()
        return _by_city(m[4], base)
    known = _iana()
    return (ZoneInfo(known[key]),) if (key := _plain(name)) in known else ()


def _by_city(text: str, base: tzinfo | None) -> tuple[tzinfo, ...]:
    out = []
    winter = [datetime(2026, 1, 15), datetime(2026, 7, 15)]
    for city in re.split(r"[,/;]", text):
        for n in _cities().get(_plain(city), ()):
            z = ZoneInfo(n)
            if base is None or min(z.utcoffset(d) for d in winter) == base.utcoffset(None):
                out.append(z)
    return tuple(out)


@dataclass(slots=True)
class Part:
    """One STANDARD or DAYLIGHT part of a described zone."""

    start: datetime
    before: timedelta
    after: timedelta
    rules: list[tuple[rules.Rule, datetime | None]] = field(default_factory=list)
    dates: list[datetime] = field(default_factory=list)


class Described(tzinfo):
    """A zone as a calendar describes it."""

    def __init__(self, name: str, parts: Sequence[Part]) -> None:
        self.name, self.parts = name, list(parts)
        self._years: dict[int, list[tuple[datetime, timedelta, timedelta]]] = {}
        first = min(self.parts, key=lambda p: p.start)
        self._oldest = first.before

    def _shifts(self, year: int) -> list[tuple[datetime, timedelta, timedelta]]:
        """(when in UTC, offset before, offset after) for the shifts that matter this year, in order."""
        if year not in self._years:
            work = rules.Work(seconds=2.0, one=50_000)
            lo, hi = datetime(max(1, year - 1), 1, 1), datetime(min(9998, year + 1), 12, 31)
            out = []
            for p in self.parts:
                at = [d for d in (p.start, *p.dates) if d <= hi]
                for r, until in p.rules:
                    old = until is not None and until < lo  # rules of the past: their last shift still counts
                    at += rules.expand(r, p.start, until - timedelta(days=800) if old else lo, hi, until, work)
                out += [(d - p.before, p.before, p.after) for d in set(at)]
                if len(out) > MOST_SHIFTS:
                    raise rules.BadRule("no zone changes its clocks so often")
            if sum(map(len, self._years.values())) > MOST_SHIFTS:
                self._years.clear()
            out.sort()
            first = bisect_right([s[0] for s in out], lo)  # of those long ago only the last one matters
            self._years[year] = out[max(0, first - 1) :]
        return self._years[year]

    def _at(self, when: datetime) -> timedelta:
        shifts = self._shifts(when.year)
        i = bisect_right([s[0] for s in shifts], when)
        return shifts[i - 1][2] if i else self._oldest

    def utcoffset(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return self._oldest
        t = dt.replace(tzinfo=None, fold=0)
        shifts = self._shifts(t.year)
        now = self._oldest
        for at, before, after in shifts:  # in an hour that does not exist, or comes twice: the offset from before
            if t < at + max(before, after):
                if t >= at + min(before, after) and dt.fold:
                    now = after
                break
            now = after
        return now

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, dt: datetime | None) -> str:
        return self.name

    def fromutc(self, dt: datetime) -> datetime:
        off = self._at(dt.replace(tzinfo=None))
        out = dt + off
        return out.replace(fold=1) if self.utcoffset(out.replace(fold=0)) != off else out


def home() -> tuple[tzinfo, bool]:
    """The server's own zone (TZ, else the machine's), and whether somebody has chosen it."""
    name = os.environ.get("TZ", "").strip().lstrip(":")
    if name:
        try:
            return ZoneInfo(name), True
        except (ValueError, OSError):
            pass
    for find in (lambda: Path("/etc/timezone").read_text().strip(),
                 lambda: str(Path("/etc/localtime").resolve()).partition("zoneinfo/")[2]):  # fmt: skip
        try:
            if n := find():
                return ZoneInfo(n), n.upper() not in ("UTC", "ETC/UTC")
        except (ValueError, OSError):
            continue
    return datetime.now(UTC).astimezone().tzinfo or UTC, False
