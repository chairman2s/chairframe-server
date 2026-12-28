"""What goes on a morning page: calendars, weather, birthdays and special days, gathered into one Edition.

    Sources(cache_dir, clock).edition(day, calendars=..., ...) -> Edition

It never raises, and takes at most about GATHER seconds plus the reading. A source that fails gives its last good
answer while that still holds, and a line in `trouble` for the people in the house, in the page's language. A plan
whose time is not certain is left out and named there: no time is better than a wrong one.

    fetch.py      addresses, limits, and the last good answers on disk
    ics.py        calendar files; rules.py (repetition), zones.py (time zones)
    birthdays.py  which events are birthdays, and whose
    met.py        the weather
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from email.utils import parsedate_to_datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from ..weathercard import Weather
from . import birthdays, fetch, ics, met, rules, words, zones
from .model import Birthday, Edition, Language, Photo, Plan, Special

if TYPE_CHECKING:
    from ..occasions import Occasions

log = logging.getLogger(__name__)

GATHER = 25.0  # seconds for all the fetching; one source gets ONE
ONE = 20.0
READING = 20.0  # seconds to work out one calendar
AT_ONCE = 8
CALENDAR_BYTES, WEATHER_BYTES = ics.MOST_BYTES, 4 * 1024 * 1024
MOST_PEOPLE = 500  # birthdays in two weeks, the nearest first
LOOK_BACK = 20  # plans at the same time that are compared to find the same one twice
JUST_NOW = 60.0  # several frames' pages in a row ask a calendar once
OLD_PLANS = 7 * 86400.0  # a calendar that has not answered for this long is left out
OLD_WEATHER = 36 * 3600.0
PUSHED_FOR = 12 * 3600.0  # Home Assistant's numbers are fresh this long
AHEAD = 14  # days of birthdays
LAST_NIGHT = 4  # what ended before this hour belongs to the day before
ONE_DAY = timedelta(days=1)

_SAY: dict[str, dict[str, str]] = {
    "nb": {
        "silent": "Kalenderen «{n}» svarte ikke.",
        "gone": "Adressen til kalenderen «{n}» virker ikke lenger.",
        "page": "Adressen til «{n}» gir en nettside, ikke en kalender.",
        "big": "Kalenderen «{n}» er for stor til å leses.",
        "address": "Adressen til kalenderen «{n}» er ikke gyldig.",
        "cut": "Kalenderen «{n}» kom ikke helt fram. Noen planer kan mangle.",
        "since": " Planene er fra {t}.",
        "missing": " Planene mangler.",
        "time": "«{n}»: klokkeslettet for {what} er uklart. Se i kalenderen.",
        "repeat": "«{n}»: gjentakelsen av {what} kan ikke leses. Se i kalenderen.",
        "broken": "«{n}»: {what} kan ikke leses. Se i kalenderen.",
        "zone": "Klokkeslettene kan være feil: serveren vet ikke hvilken tidssone huset er i (TZ).",
        "weather": "Værvarselet kunne ikke hentes.",
        "old_weather": "Nytt værvarsel kunne ikke hentes. Dette er fra {t}.",
        "all": "Noe av innholdet kunne ikke leses.",
        "today": "i dag kl. {c}",
        "yesterday": "i går kl. {c}",
        "private": "Privat",
        "one": "en plan",
        "many": "{n} planer",
    },
    "en": {
        "silent": "The calendar “{n}” did not answer.",
        "gone": "The address of the calendar “{n}” no longer works.",
        "page": "The address of “{n}” gives a web page, not a calendar.",
        "big": "The calendar “{n}” is too big to read.",
        "address": "The address of the calendar “{n}” is not valid.",
        "cut": "The calendar “{n}” did not arrive whole. Some plans may be missing.",
        "since": " The plans are from {t}.",
        "missing": " Its plans are missing.",
        "time": "“{n}”: the time of {what} is not certain. Look in the calendar.",
        "repeat": "“{n}”: how {what} repeats cannot be read. Look in the calendar.",
        "broken": "“{n}”: {what} cannot be read. Look in the calendar.",
        "zone": "The times may be wrong: the server does not know the house's time zone (TZ).",
        "weather": "The weather forecast could not be fetched.",
        "old_weather": "No new weather forecast could be fetched. This one is from {t}.",
        "all": "Some of the content could not be read.",
        "today": "today at {c}",
        "yesterday": "yesterday at {c}",
        "private": "Private",
        "one": "a plan",
        "many": "{n} plans",
    },
}


@dataclass(frozen=True)
class Calendar:
    name: str  # as a person knows it: "Emma"
    url: str = field(repr=False)  # a secret: whoever has it can read the calendar
    ink: str = "blue"


@dataclass(slots=True)
class _Got:
    """What a source gave: new, or kept from before."""

    body: bytes | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    why: str = ""  # what went wrong, if anything did


@dataclass(slots=True)
class _Found:
    """A plan, with what is needed to see that it is the same one in two calendars."""

    plan: Plan
    uid: str
    calendar: int


class Sources:
    def __init__(
        self,
        cache_dir: Path,
        clock: Callable[[], float | datetime] = time.time,
        *,
        zone: tzinfo | None = None,
        get: Callable[..., fetch.Answer] = fetch.get,
    ) -> None:
        self._clock, self._zone, self._get = clock, zone, get
        self.kept = fetch.Kept(Path(cache_dir), self._now)
        self._running: dict[str, _Job] = {}  # what is being fetched, by address
        self._lock = threading.Lock()

    def _now(self) -> float:
        now = self._clock()
        return now.timestamp() if isinstance(now, datetime) else float(now)

    def edition(
        self,
        day: date,
        *,
        calendars: Sequence[Calendar] = (),
        language: Language = "nb",
        place: str = "",
        latitude: float | None = None,
        longitude: float | None = None,
        occasions: Occasions | None = None,
        pushed_weather: Weather | None = None,
        pushed_events: list[Plan] | None = None,
        photo: Photo | None = None,
    ) -> Edition:
        """All that goes on the page of this day. Pushed plans are local; all day is from midnight to midnight, or
        without a start (then they are the day's own)."""
        lang: Language = "en" if language == "en" else "nb"
        home, chosen = (self._zone, True) if self._zone else zones.home()
        made = datetime.fromtimestamp(self._now(), UTC).astimezone(home)
        e = Edition(day=day, made=made, language=lang, place=place, photo=photo)
        g = _Gathering(self, e, home, chosen)
        steps: list[Callable[[], None]] = [
            lambda: g.fetch(calendars, latitude, longitude, pushed_weather),
            lambda: g.occasions(occasions),
            lambda: g.pushed_plans(pushed_events or []),
            g.calendars,
            lambda: g.weather(pushed_weather),
            g.finish,
        ]
        for step in steps:
            try:
                step()
            except Exception as err:  # a page without one part is better than no page
                log.error("the morning page: %s in %s", type(err).__name__, _where(err))
                g.say("all")
        return e

    def together(self, jobs: dict[str, Callable[[], _Got]], seconds: float) -> dict[str, _Got]:
        """Runs the jobs at the same time, and stops waiting after so many seconds. What another page is fetching just
        now is waited for; what still runs long after its time is not asked for again."""
        until, turn = time.monotonic() + seconds, threading.Semaphore(AT_ONCE)
        mine: dict[str, _Job] = {}
        with self._lock:
            for key, work in jobs.items():
                job = self._running.get(key)
                if job is None:
                    job = self._running[key] = _Job(turn, until, work, partial(self._ended, key))
                    job.thread.start()
                elif time.monotonic() > job.until:
                    continue
                mine[key] = job
        for job in mine.values():
            job.thread.join(max(0.0, until - time.monotonic()))
        return {k: got for k, j in mine.items() if (got := j.got)}

    def _ended(self, key: str) -> None:
        """Lets go of a fetch: its answer can be big, and the next page is a day away."""
        with self._lock:
            self._running.pop(key, None)


def _where(err: BaseException) -> str:
    """Where an error came from, without its text: that can hold what is in a calendar."""
    tb = err.__traceback__
    while tb and tb.tb_next:
        tb = tb.tb_next
    return f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}" if tb else "?"


class _Job:
    """One fetch, in a thread of its own. (A pool would wait for the slow ones when the server stops.)"""

    def __init__(
        self, turn: threading.Semaphore, until: float, work: Callable[[], _Got], ended: Callable[[], None]
    ) -> None:
        self.turn, self.until, self.work, self.ended = turn, until, work, ended
        self.got: _Got | None = None
        self.thread = threading.Thread(target=self._run, name="morning", daemon=True)

    def _run(self) -> None:
        try:
            with self.turn:
                if time.monotonic() < self.until:  # otherwise nobody waits for it any more
                    self.got = self.work()
        except Exception as err:
            log.error("the morning page: %s in %s", type(err).__name__, _where(err))
        finally:
            self.ended()


class _Gathering:
    """The work on one edition."""

    def __init__(self, sources: Sources, e: Edition, home: tzinfo, chosen: bool) -> None:
        self.s, self.e, self.home, self.chosen = sources, e, home, chosen
        self.got: dict[str, _Got] = {}
        self.cals: list[Calendar] = []
        self.spot: tuple[float, float] | None = None
        self.found: dict[date, list[_Found]] = {e.day: [], e.day + ONE_DAY: []}
        self.people: list[tuple[Birthday, bool]] = []  # with whether they come from Occasions
        self.elsewhere = False  # another source says that this house is in another time zone

    # ---- words ----

    def _text(self, key: str, **values: object) -> str:
        return _SAY[self.e.language][key].format(**values)

    def say(self, key: str, **values: object) -> None:
        line = self._text(key, **values)
        if line not in self.e.trouble:
            self.e.trouble.append(line)

    def _since(self, at: float) -> str:
        """When an old answer is from, as a person says it."""
        t = datetime.fromtimestamp(at, UTC).astimezone(self.home)
        c, days = words.clock(t, self.e.language), (self.e.made.date() - t.date()).days
        if days in (0, 1):
            return self._text("yesterday" if days else "today", c=c)
        name = words.WEEKDAYS[self.e.language][t.weekday()]
        return f"{name} {words.day_month(t.date(), self.e.language)}"

    # ---- fetching ----

    def fetch(self, calendars: Sequence[Calendar], latitude: float | None, longitude: float | None,
              pushed: Weather | None) -> None:  # fmt: skip
        self.cals = [c for c in calendars if c.url.strip()]
        jobs: dict[str, Callable[[], _Got]] = {}
        for c in self.cals:
            jobs.setdefault("ics " + c.url.strip(), lambda c=c: self._calendar(c))
        if latitude is not None and longitude is not None:
            lat, lon = float(latitude), float(longitude)
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                self.spot = (lat, lon)
                w = self._from_home(pushed)
                if w is None or not met.full(w.hours):
                    jobs["met"] = self._met
        got = self.s.together({self._key(j): work for j, work in jobs.items()}, GATHER)
        self.got = {j: got[k] for j in jobs if (k := self._key(j)) in got}
        self.s.kept.tidy({self._key(j) for j in jobs})

    def _key(self, job: str) -> str:
        return met.URL.format(lat=self.spot[0], lon=self.spot[1]) if job == "met" and self.spot else job

    def _old(self, job: str) -> tuple[dict[str, Any], bytes] | None:
        return self.s.kept.read(self._key(job))

    def _calendar(self, c: Calendar) -> _Got:
        """The calendar's file: asks its server, unless that was just now."""
        key, now = "ics " + c.url.strip(), self.s._now()
        old = self._old(key)
        if old and 0 <= now - old[0]["at"] < JUST_NOW:
            return _Got(old[1], old[0])
        ask = {}
        if old and old[0].get("etag"):
            ask["If-None-Match"] = old[0]["etag"]
        if old and old[0].get("modified"):
            ask["If-Modified-Since"] = old[0]["modified"]
        try:
            a = self.s._get(c.url, seconds=ONE, most=CALENDAR_BYTES, headers=ask)
        except fetch.Failed as err:
            log.warning("the calendar %r: %s", c.name, err)
            return _Got(why=err.why)
        if a.status == 304 and old:
            self.s.kept.write(key, {**old[0], "at": now}, old[1])
            return _Got(old[1], {**old[0], "at": now})
        if a.status != 200:
            return _Got(why="silent")
        charset = re.search(r"charset=\"?([\w.:-]+)", a.headers.get("content-type", ""), re.I)
        meta = {"at": now, "etag": a.headers.get("etag"), "modified": a.headers.get("last-modified"),
                "charset": charset[1] if charset else ""}  # fmt: skip
        return _Got(a.body, meta, "new")  # kept when it has been read, and is whole

    def _met(self) -> _Got:
        """MET's forecast. Before its Expires the kept one is used, as MET asks for."""
        key, now = self._key("met"), self.s._now()
        old = self._old("met")
        if old and old[0]["at"] <= now < old[0].get("expires", 0):
            return _Got(old[1], old[0])
        ask = {"If-Modified-Since": old[0]["modified"]} if old and old[0].get("modified") else {}
        try:
            a = self.s._get(key, seconds=ONE, most=WEATHER_BYTES, headers=ask)
        except fetch.Failed as err:
            log.warning("MET's forecast: %s", err)
            return _Got(why="silent")
        meta: dict[str, Any] = {"at": now, "expires": now + 600.0, "modified": a.headers.get("last-modified")}
        try:
            until = parsedate_to_datetime(a.headers.get("expires", "")).timestamp()
            meta["expires"] = min(max(until, now + 60), now + 6 * 3600)
        except (ValueError, TypeError):
            pass
        if a.status == 304 and old:
            meta = {**old[0], **{k: v for k, v in meta.items() if v}}
            self.s.kept.write(key, meta, old[1])
            return _Got(old[1], meta)
        try:
            series = json.loads(a.body)["properties"]["timeseries"]
            if not met.points(series, UTC):
                raise ValueError("no numbers")
        except (ValueError, KeyError, TypeError):
            return _Got(why="silent")
        if old:  # the hours that have passed are no longer in the forecast: today's high may be among them
            first = series[0]["time"]
            floor = (datetime.fromtimestamp(now, UTC) - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            series = [p for p in json.loads(old[1]) if floor <= p["time"] < first] + series
        body = json.dumps(series, separators=(",", ":")).encode()
        self.s.kept.write(key, meta, body)
        return _Got(body, meta)

    # ---- special days ----

    def occasions(self, occasions: Occasions | None) -> None:
        if occasions is None:
            return
        from ..occasions import Occasion, on

        def when(rule: str, year: int, birthday: bool) -> date | None:
            d = on(rule, year)
            if d is None and rule == "02-29" and birthday:
                return date(year, 2, 28)  # who is born on 29 February has a birthday every year
            return d

        day, last = self.e.day, self.e.day + timedelta(days=AHEAD)
        special = []
        for item in occasions.describe([])["occasions"]:
            if not item["enabled"]:
                continue
            o = Occasion(**{k: item[k] for k in ("id", "name", "rule", "scene", "builtin", "born")})
            birthday = not o.builtin and (o.born is not None or o.scene == "birthday")
            if when(o.rule, day.year, birthday) == day:
                number = o.context(day).number
                rank = (0 if birthday else 1 if o.scene else 2, o.builtin)
                special.append((rank, Special(o.name, o.scene, o.age(day) or None, number)))
            for year in {day.year, last.year} if birthday else ():
                d = when(o.rule, year, birthday)
                if d and day <= d <= last and not (o.born and o.born > d.year):
                    self.people.append((Birthday(birthdays.person(o.name), d, o.age(d) or None), True))
        self.e.special = [sp for _, sp in sorted(special, key=lambda x: x[0])]

    # ---- calendars ----

    def pushed_plans(self, plans: list[Plan]) -> None:
        """Plans that Home Assistant sent."""
        for p in plans:
            start, end = (t if t is None or t.tzinfo else t.replace(tzinfo=self.home) for t in (p.start, p.end))
            made: ics.Event
            if start is None:
                made = ics.Event(p.title, self.e.day, self.e.day + ONE_DAY, p.place)
            else:
                start, end = start.astimezone(self.home), end.astimezone(self.home) if end else None
                made = ics.Event(p.title, start, end if end and end > start else None, p.place)
            self._add(made, Calendar(p.who, "", p.ink), -1)
            self._birthday(made, False)

    def calendars(self) -> None:
        for i, c in enumerate(self.cals):
            try:
                self._one_calendar(i, c)
            except rules.TooMuch:
                self.say("big", n=_short(c.name))
            except Exception as err:
                log.error("the calendar %r: %s in %s", c.name, type(err).__name__, _where(err))
                self.say("silent", n=_short(c.name))

    def _one_calendar(self, i: int, c: Calendar) -> None:
        job = "ics " + c.url.strip()
        name = _short(c.name)
        got = self.got.get(job) or _Got(why="silent")
        if all(x.url.strip() != c.url.strip() for x in self.cals[i + 1 :]):
            self.got.pop(job, None)  # it can be big, and there are more calendars
        why, read = got.why, None
        if got.body is not None:
            why = ""
            try:
                read = self._read(got.body, got.meta, c)
            except ics.NotACalendar:
                why = "page" if got.body.lstrip()[:1] == b"<" else "silent"
            except rules.TooMuch:
                why = "big"
            if read and not read[0].whole:
                why = "cut"
            elif read and got.why == "new":
                self.s.kept.write(job, got.meta, got.body)
        if why and (old := self._old(job)) and self.s._now() - old[0]["at"] < OLD_PLANS:
            try:
                read = self._read(old[1], old[0], c)
            except rules.TooMuch:  # kept by a server that took bigger files
                old = None
        else:
            old = None
        if old:
            self.e.trouble.append(
                self._text("silent" if why == "cut" else why, n=name) + self._text("since", t=self._since(old[0]["at"]))
            )
        elif why:
            self.e.trouble.append(self._text(why, n=name) + ("" if why == "cut" else self._text("missing")))
        if read is None:
            return
        feed, events, doubts, ahead = read
        self._place_says(feed.zone)
        for ev in events:
            if not ev.leap:
                self._add(ev, c, i)
        listed = birthdays.is_birthday_calendar(feed.name) or birthdays.is_birthday_calendar(c.name)
        for ev in ahead:
            self._birthday(ev, listed)
        for kind in ("time", "repeat", "broken"):
            titles = [d.title for d in doubts if d.kind == kind]
            if titles:
                q = "«{}»" if self.e.language == "nb" else "“{}”"
                one = q.format(_short(titles[0], 32)) if titles[0] else self._text("one")
                self.say(kind, n=name, what=one if len(titles) == 1 else self._text("many", n=len(titles)))

    def _read(self, body: bytes, meta: dict[str, Any], c: Calendar
              ) -> tuple[ics.Feed, list[ics.Event], list[ics.Doubt], list[ics.Event]]:  # fmt: skip
        """A calendar, what is on its two days, and what may be a birthday in the next weeks: all within READING."""
        work, day, owner = rules.Work(READING), self.e.day, _owner(c.url)
        feed = ics.read(body, meta.get("charset") or "", work)
        events, doubts = feed.between(day, day + ONE_DAY, self.home, work, owner)
        ahead = feed.between(day, day + timedelta(days=AHEAD), self.home, work, owner, True)[0]
        return feed, events, doubts, ahead

    def _place_says(self, zone: str) -> None:
        """Notes when a calendar is about another time zone than the server thinks it is in."""
        if self.chosen or not zone or zone.upper() in ("UTC", "GMT", "ETC/UTC", "ETC/GMT"):
            return
        noon = datetime(self.e.day.year, self.e.day.month, self.e.day.day, 12)
        there = zones.named(zone)
        if there and there[0].utcoffset(noon) != self.home.utcoffset(noon):
            self.elsewhere = True

    def _whole_days(self, ev: ics.Event) -> tuple[date, date] | None:
        """The days of an event that lasts from midnight to midnight, also when it is written with times."""
        if ev.all_day:
            assert ev.end
            return ev.start, ev.end  # type: ignore[return-value]
        s, t = ev.start, ev.end
        assert isinstance(s, datetime)
        if (s.hour, s.minute) != (0, 0):
            return None
        if t is None:
            return s.date(), s.date() + ONE_DAY
        assert isinstance(t, datetime)
        if (t.hour, t.minute) == (23, 59):
            return s.date(), t.date() + ONE_DAY
        return (s.date(), t.date()) if (t.hour, t.minute) == (0, 0) and t.date() > s.date() else None

    def _add(self, ev: ics.Event, c: Calendar, i: int) -> None:
        """Puts the event on today's list, tomorrow's, or both."""
        days = self._whole_days(ev)
        title = self._text("private") if ev.private else ev.title
        base = Plan(title, None, None, "" if ev.private else ev.place, c.name, c.ink)
        for d, plans in self.found.items():
            if days:
                if days[0] <= d < days[1]:
                    plans.append(_Found(base, ev.uid, i))
                continue
            s, t = ev.start, ev.end
            assert isinstance(s, datetime) and (t is None or isinstance(t, datetime))
            a, b = (datetime(x.year, x.month, x.day, tzinfo=self.home) for x in (d, d + ONE_DAY))
            u, v = s.astimezone(UTC), (t or s).astimezone(UTC)
            if u >= b.astimezone(UTC) or v < a.astimezone(UTC):
                continue
            if u < a.astimezone(UTC):
                if v >= b.astimezone(UTC) - timedelta(minutes=1):  # goes on all through the day
                    plans.append(_Found(base, ev.uid, i))
                    continue
                if d != self.e.day or t is None or v <= a.replace(hour=LAST_NIGHT).astimezone(UTC):
                    continue  # tomorrow's list has what begins then; and last night's party is over
            plans.append(_Found(replace(base, start=s, end=t), ev.uid, i))

    # ---- birthdays ----

    def _birthday(self, ev: ics.Event, listed: bool) -> None:
        days = self._whole_days(ev)
        if not days or days[1] - days[0] != ONE_DAY or ev.private:
            return
        if not self.e.day <= days[0] <= self.e.day + timedelta(days=AHEAD):
            return
        if (found := birthdays.find(ev.title, listed)) is None:
            return
        age = days[0].year - found.born if found.born and found.born < days[0].year else None
        if age is None and not ev.repeats:  # in a series "Jonas 40 år" was right only once
            age = found.age
        self.people.append((Birthday(found.name, days[0], age), False))

    def _everyone(self) -> list[Birthday]:
        """Each person once: as people wrote it in Occasions, otherwise with the age and the longest name."""
        out: list[tuple[Birthday, bool]] = []
        mine = [x for x in self.people if x[1]]
        others = [x for x in self.people if not x[1]]
        if len(others) > MOST_PEOPLE:
            others = sorted(others, key=lambda x: x[0].day)[:MOST_PEOPLE]
        for b, own in mine + others:
            for i, (o, o_own) in enumerate(out):
                if (o.day == b.day and birthdays.same(o.name, b.name)) or o.name.casefold() == b.name.casefold():
                    name = o.name if o_own or len(o.name) >= len(b.name) else b.name
                    out[i] = (Birthday(name, o.day, o.age or b.age), o_own)
                    break
            else:
                out.append((b, own))
        return sorted((b for b, _ in out), key=lambda b: (b.day, b.name.casefold()))

    # ---- the weather ----

    def _from_home(self, w: Weather | None, within: float = PUSHED_FOR) -> met.Forecast | None:
        """Home Assistant's numbers, when they are fresh and say how the page's day will be."""
        if w is None:
            return None
        at = w.now if w.now.tzinfo else w.now.replace(tzinfo=self.home)
        if not -3600 <= self.e.made.timestamp() - at.timestamp() < within:
            return None
        return met.pushed(w, self.e.day, self.home, place=self.e.place, made=self.e.made)

    def weather(self, pushed: Weather | None) -> None:
        if pushed and not self.chosen and pushed.now.tzinfo:
            self.elsewhere |= pushed.now.utcoffset() != pushed.now.astimezone(self.home).utcoffset()
        mine = self._from_home(pushed)
        if mine and met.full(mine.hours):
            self.e.weather = mine
            return
        other, at = self._from_met()
        old = at is not None
        if mine:
            self.e.weather = met.with_hours(mine, other) if other else mine
            return
        if other is None:
            other = self._from_home(pushed, OLD_WEATHER)
            at = pushed.now.timestamp() if other and pushed else None
            old = other is not None
        self.e.weather = other
        if other is None and (self.spot or pushed):
            self.say("weather")
        elif old and at is not None:
            self.say("old_weather", t=self._since(at))

    def _from_met(self) -> tuple[met.Forecast | None, float | None]:
        """MET's forecast, and since when when it is an old one."""
        if not self.spot:
            return None, None
        got, at = self.got.get("met") or _Got(why="silent"), None
        body = got.body
        if body is None:
            old = self._old("met")
            if old is None or self.s._now() - old[0]["at"] > OLD_WEATHER:
                return None, None
            body, at = old[1], old[0]["at"]
        w = met.forecast(json.loads(body), self.e.day, self.home, place=self.e.place, language=self.e.language,
                         made=self.e.made)  # fmt: skip
        return w, at if w else None

    # ---- the end ----

    def finish(self) -> None:
        """Lists in order, everything once."""
        e = self.e
        e.birthdays = self._everyone()
        lists = []
        for d, found in self.found.items():
            plans = _once(found)
            told = {_same_day(sp.name) for sp in e.special} if d == e.day else set()
            told |= {_same_day(words.special_name(sp, d, e.language)) for sp in e.special} if d == e.day else set()
            kept: list[Plan] = []
            born, looks = [b.name for b in e.birthdays if b.day == d], 100_000
            for p in plans:
                if p.start is None:
                    who = birthdays.find(p.title, birthdays.is_birthday_calendar(p.who)) if born else None
                    looks -= len(born) if who else 0
                    if who and looks > 0 and any(birthdays.same(b, who.name) for b in born):
                        continue  # among the birthdays
                    if _same_day(p.title) in told:
                        continue  # on top of the page
                kept.append(p)
            lists.append(kept)
        e.plans, e.tomorrow = lists
        if self.elsewhere:
            self.say("zone")


def _short(text: str, most: int = 24) -> str:
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def _owner(url: str) -> str:
    """Whose calendar it is, when the address says so, as Google's do."""
    m = re.search(r"/ical/([^/]+@[^/]+)/", unquote(url.partition("?")[0]))
    return m[1].lower() if m else ""


def _same_day(name: str) -> str:
    """A special day's name in one way: "Første juledag" and "1. juledag"."""
    text = re.sub(r"\s+", " ", name.casefold().replace("’", "'")).strip(" .!")
    for word, n in (("første", "1."), ("andre", "2."), ("annen", "2."), ("tredje", "3."), ("fjerde", "4.")):
        text = re.sub(rf"^{word} ", n + " ", text)
    return re.sub(r"dagen$", "dag", text)


def _once(found: list[_Found]) -> list[Plan]:
    """The plans in order, the same one from two calendars only once, with both names."""
    out: list[tuple[_Found, list[str]]] = []
    at: dict[tuple[object, ...], list[int]] = {}  # by title, and by UID
    for f in found:
        p = f.plan
        start, title = p.start.astimezone(UTC) if p.start else None, " ".join(p.title.casefold().split())
        near = [at.setdefault((start, "title", title), [])]
        if f.uid:
            near.append(at.setdefault((start, "uid", f.uid), []))
        for i in sorted({i for places in near for i in places[:LOOK_BACK]}):
            old, who = out[i]
            q = old.plan
            same_title = i in near[0][:LOOK_BACK]
            same_end = p.end is None or q.end is None or p.end == q.end
            uid = bool(f.uid) and f.uid == old.uid and f.calendar != old.calendar
            if (same_title and same_end) or (uid and p.end == q.end):
                if p.who and p.who not in who:
                    who.append(p.who)
                out[i] = (replace(old, plan=replace(q, end=q.end or p.end, place=q.place or p.place)), who)
                break
        else:
            for places in near:
                places.append(len(out))
            out.append((f, [p.who] if p.who else []))
    plans = [replace(f.plan, who=", ".join(who)) for f, who in out]
    late = datetime.max.replace(tzinfo=UTC)
    order = {id(p): i for i, p in enumerate(plans)}
    return sorted(plans, key=lambda p: (p.start is not None, p.start or late, p.end or late, order[id(p)]))
