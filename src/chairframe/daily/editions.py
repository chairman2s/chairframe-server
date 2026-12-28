"""When a morning page is made, and which one a frame gets (docs/morning-page.md).

A page is for one day and one frame. It changes at the time people chose, in the server's own time zone. It is made an
hour before, made again ten minutes before if no frame has it yet, and then stays the same all day. A frame that wakes
within that hour gets the new day's page, since a sleeping frame's clock is not exact.

What people change is on the next page. Today's is only made again when they press Show now.

A frame that has no page yet gets one of today's date at once, also when that is before today's page would go up. It is
made again when its time comes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import secrets
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from PIL import Image

from ..trmnl import makes_sense
from ..weathercard import Day, Hour, Weather
from . import ink
from .fetch import Failed, clean
from .model import Edition, Inks, Language, Page, Panel, Photo, Plan

if TYPE_CHECKING:
    from ..config import Config
    from ..devices import Device, Devices
    from ..occasions import Occasions

log = logging.getLogger(__name__)

EARLY = 3600.0  # a frame that wakes this long before the change gets the new day's page
AHEAD, EACH = 300.0, 60.0  # made this long before a frame could ask for it, and so much more for each frame
FRESH = 600.0  # and again this long before the change, with the last forecast, when no frame has it yet
WAIT, WAIT_BLOOMIN8 = 8.0, 30.0  # how long a frame waits for its page: TRMNL gives up after 15 s, a Bloomin8 after 60
SHOW_WAIT = 50.0  # Show now, where the server calls the frame
SOON = 600.0  # the page is still being made: ask again after this
TRY_AGAIN = 300.0  # after one that could not be made
CHECK = 20.0
KEEP = 3  # pages per frame
REMEMBER = 60  # photos that were on a page lately
LOOK_AT = 12  # photos compared for one page
PUSHED_EVENTS_FOR = 48 * 3600.0  # how old weather may be is decided in sources.py
PUSHES_STOPPED = 3 * 3600.0  # they come every hour: after this long without, the page says so
MAX_CALENDARS = 10
FORMAT = 1

TIME = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
COLOURS = ("blue", "red", "green", "black")  # yellow cannot be read on paper
_CAMERA = r"(?i)\b(img|dsc[fn]?|pxl|mvimg|image|photo|bilde|wa|whatsapp|at|screenshot)(?=[\W\d_]|$)"
PPI = {(1200, 1600): 150, (480, 800): 127, (758, 1024): 212, (1072, 1448): 300, (1404, 1872): 227, (300, 400): 119}


class BadMorning(ValueError):
    """For people: what is wrong with the settings."""


class Gone(Exception):
    """The frame was removed while its page was being made."""


# ---- what people choose ----


@dataclass(frozen=True, slots=True)
class CalendarLink:
    """`url` is a secret: whoever has it can read the calendar. It never goes to the web UI or the log."""

    id: str
    name: str
    url: str
    ink: str = "blue"

    def view(self) -> dict[str, Any]:
        try:
            host = urlsplit(self.url).hostname or ""
        except ValueError:  # one that was saved before addresses were looked at closely
            host = ""
        return {"id": self.id, "name": self.name, "ink": self.ink, "from": host}


@dataclass(frozen=True, slots=True)
class Morning:
    """One frame's morning page. Whether it is on is a feature of the frame (features.py)."""

    time: str = "05:30"
    language: Language = "nb"
    place: str = ""
    latitude: float | None = None
    longitude: float | None = None
    calendars: tuple[CalendarLink, ...] = ()
    photo: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Morning:
        links = tuple(CalendarLink(**{k: str(c[k]) for k in ("id", "name", "url", "ink")}) for c in d["calendars"])
        time = str(d["time"])
        if not re.fullmatch(TIME, time):
            raise ValueError(time)
        return cls(
            time,
            "en" if d["language"] == "en" else "nb",
            str(d["place"]),
            d["latitude"],
            d["longitude"],
            links,
            bool(d["photo"]),
        )

    def view(self) -> dict[str, Any]:
        return self.to_dict() | {"calendars": [c.view() for c in self.calendars]}

    def changed(self, **new: Any) -> Morning:
        """`calendars`: dicts with a name and an ink, and an `url` or the `id` of one whose address is kept."""
        if (links := new.get("calendars")) is not None:
            if len(links) > MAX_CALENDARS:
                raise BadMorning(f"at most {MAX_CALENDARS} calendars")
            new["calendars"] = tuple(self._link(c) for c in links)
        to = replace(self, **new)
        if (to.latitude is None) != (to.longitude is None):
            raise BadMorning("both latitude and longitude, or none of them")
        return to

    def _link(self, c: dict[str, Any]) -> CalendarLink:
        old = next((k for k in self.calendars if k.id == c.get("id")), None)
        name, url = " ".join(str(c["name"]).split()), str(c.get("url") or "").strip()
        if not name:
            raise BadMorning("every calendar needs a name")
        if not url and old:
            url = old.url
        if not re.fullmatch(r"(https?|webcals?)://[^\s/]+\S*", url, re.IGNORECASE):
            raise BadMorning(f"{name}: paste the calendar's address, which starts with https://")
        try:
            clean(url)
        except (Failed, ValueError):
            raise BadMorning(f"{name}: that is not a whole address. Copy it from the calendar again") from None
        if c["ink"] not in COLOURS:
            raise BadMorning(f"{name}: no colour called {c['ink']!r}")
        return CalendarLink(old.id if old else secrets.token_hex(4), name, url, c["ink"])


# ---- days, in the server's own time zone ----


def changes_at(day: date, time: str) -> float:
    """When this day's page goes up. In the night that skips an hour, a time that is not there is an hour later."""
    hour, minute = map(int, time.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute).timestamp()


def day_at(now: float, time: str, early: float = EARLY) -> date:
    """The day whose page a frame that asks now gets."""
    day = datetime.fromtimestamp(now).date() + timedelta(days=1)
    while changes_at(day, time) - early > now:
        day -= timedelta(days=1)
    return day


def zone() -> dict[str, Any]:
    """The server's time zone, and whether anybody chose it: a container without TZ runs in UTC, and then the page
    changes at the wrong time and has the wrong times on it."""
    from .zones import home

    tz, chosen = home()
    now = datetime.now().astimezone()
    return {"name": str(tz), "known": chosen and now.utcoffset() == now.astimezone(tz).utcoffset()}


def panel_of(d: Device) -> Panel | None:
    """The frame's panel as people read it. None: it never said its size, or one that cannot be."""
    m = re.fullmatch(r"(\d+)x(\d+)", d.screen)
    if m is None:
        return None
    short, long = sorted((int(m[1]), int(m[2])))
    if not d.bloomin8 and not makes_sense((short, long)):  # a Bloomin8 frame was asked when it was connected
        return None
    inks, ppi = (d.pull.inks, d.pull.ppi) if d.pull else (Inks.SIX, 0)
    ppi = ppi or (125 if (short, long) == (480, 800) and inks is not Inks.SIX else PPI.get((short, long), 150))
    return Panel(long, short, inks, ppi) if d.player.orientation == "landscape" else Panel(short, long, inks, ppi)


# ---- what Home Assistant sends ----


@dataclass(frozen=True, slots=True)
class Event:
    """An event from Home Assistant. An all-day one has dates; its last day is the day before `end`."""

    title: str
    start: datetime | date
    end: datetime | date
    who: str = ""
    place: str = ""
    ink: str = "blue"

    def plan(self) -> Plan:
        """As sources.py takes it: all day is from midnight to midnight, in the server's time zone."""
        start, end = _time(self.start), _time(self.end)
        if not isinstance(self.start, datetime) and end <= start:
            end = _time(_day(self.start) + timedelta(days=1))
        return Plan(self.title, start, end, self.place, self.who, self.ink)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"start": self.start.isoformat(), "end": self.end.isoformat()}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Event:
        return cls(**(d | {"start": _when(d["start"]), "end": _when(d["end"])}))


def _day(t: datetime | date) -> date:
    return t.date() if isinstance(t, datetime) else t


def _time(t: datetime | date) -> datetime:
    return (t if isinstance(t, datetime) else datetime(t.year, t.month, t.day)).astimezone()


def _when(text: str) -> datetime | date:
    return date.fromisoformat(text) if len(text) == 10 else datetime.fromisoformat(text)


@dataclass(slots=True)
class Pushed:
    weather: Weather | None = None
    weather_at: float = 0.0
    events: list[Event] | None = None
    events_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        w = json.loads(json.dumps(asdict(self.weather), default=datetime.isoformat)) if self.weather else None
        return {
            "weather": w,
            "weather_at": self.weather_at,
            "events": None if self.events is None else [e.to_dict() for e in self.events],
            "events_at": self.events_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Pushed:
        w = d["weather"]
        if w:
            hours = [Hour(**(h | {"time": datetime.fromisoformat(h["time"])})) for h in w["hours"]]
            days = [Day(**(x | {"time": datetime.fromisoformat(x["time"])})) for x in w["days"]]
            w = Weather(**(w | {"now": datetime.fromisoformat(w["now"]), "hours": hours, "days": days}))
        events = None if d["events"] is None else [Event.from_dict(e) for e in d["events"]]
        return cls(w or None, float(d["weather_at"]), events, float(d["events_at"]))


# ---- the pages ----


@dataclass(slots=True)
class Issue:
    """One page as it was made: a picture in exact inks, `<id>.png`, the way people read it."""

    id: str
    day: date
    made: float
    size: tuple[int, int]
    inks: Inks
    settings: str  # what it was made from, to see that people changed something
    given: bool = False  # a frame has been offered it: from now on it stays
    before: bool = False  # made before its time, since there was no other: made again when that comes
    trouble: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"day": self.day.isoformat()}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Issue:
        return cls(
            str(d["id"]),
            date.fromisoformat(d["day"]),
            float(d["made"]),
            (int(d["size"][0]), int(d["size"][1])),
            Inks(d["inks"]),
            str(d["settings"]),
            bool(d["given"]),
            bool(d.get("before", False)),
            [str(t) for t in d["trouble"]],
        )

    def fits(self, p: Panel) -> bool:
        return self.size == (p.width, p.height) and self.inks == p.inks


@dataclass(frozen=True, slots=True)
class Offer:
    """What a frame gets now. Without an issue: `late` is one still being made, `failed` one that cannot be."""

    state: Literal["page", "late", "failed"]
    wake_at: float
    issue: Issue | None = None


class Editions:
    def __init__(
        self,
        config: Config,
        devices: Devices,
        occasions: Occasions,
        *,
        clock: Callable[[], float],
        wait: float = WAIT,
    ) -> None:
        self._dir = config.data_dir / "editions"
        self._devices, self._occasions, self._clock, self._wait = devices, occasions, clock, wait
        self.sources: Any = None  # sources.Sources and page.render, fetched when the first page is made: they need
        self.render: Callable[[Edition, Panel], Page] | None = None  # numpy, fonts and more
        self._lock = threading.RLock()
        self._issues: dict[str, list[Issue]] = {}  # device -> its latest, newest last
        self._photos: dict[str, list[str]] = {}  # device -> the photos on its latest pages
        self._pushed: dict[str, Pushed] = {}  # device, or "" for every frame
        self._jobs: dict[tuple[str, date], Future[Issue]] = {}
        self._asked: set[tuple[str, date]] = set()  # the jobs of Show now
        self._failed: dict[tuple[str, date], float] = {}
        self._late: dict[str, date] = {}  # device -> the day it was told to come back for
        self._pool = ThreadPoolExecutor(2, thread_name_prefix="morning-page")
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None

    # ---- saved ----

    def load(self) -> None:
        self._read()
        with self._lock:
            known = {self.path(i) for issues in self._issues.values() for i in issues}
        for left in [*self._dir.glob("*.png"), *self._dir.glob("*.tmp"), *(self._dir / "sources").glob("*.tmp")]:
            if left not in known:  # the server was stopped in the middle, or the frame was removed
                left.unlink(missing_ok=True)

    def _read(self) -> None:
        try:
            data = json.loads((self._dir / "index.json").read_text(encoding="utf-8"))
            if data.get("format") != FORMAT:
                return
            with self._lock:
                for id_, r in data["devices"].items():
                    issues = [Issue.from_dict(i) for i in r["issues"]]
                    self._issues[id_] = [i for i in issues if self.path(i).is_file()]
                    self._photos[id_] = [str(p) for p in r["photos"]]
                self._pushed = {k: Pushed.from_dict(p) for k, p in data["pushed"].items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("ignoring unreadable morning pages: %r", e)

    def _save(self) -> None:
        """Call with the lock held."""
        ids = self._issues.keys() | self._photos.keys()
        data = {
            "format": FORMAT,
            "devices": {
                i: {"issues": [x.to_dict() for x in self._issues.get(i, [])], "photos": self._photos.get(i, [])}
                for i in sorted(ids)
            },
            "pushed": {k: p.to_dict() for k, p in self._pushed.items()},
        }
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            tmp = self._dir / "index.json.tmp"
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._dir / "index.json")
        except OSError as e:
            log.error("cannot save the morning pages: %s", e)

    def path(self, issue: Issue) -> Path:
        return self._dir / f"{issue.id}.png"

    def forget(self, device: str) -> None:
        with self._lock:
            for i in self._issues.pop(device, []):
                self.path(i).unlink(missing_ok=True)
            self._photos.pop(device, None)
            self._pushed.pop(device, None)
            self._save()

    # ---- which page a frame gets ----

    def offer(self, d: Device, wait: float | None = None) -> Offer:
        """For a frame that asks now. Answers within `wait` seconds, also while the page is being made. Then the frame
        is asked to come back once; if there is no page then either, it sleeps until the next one."""
        now = self._clock()
        day, up = self._day(d, now)
        until = changes_at(up + timedelta(days=1), d.morning.time)
        issue = self._ready(d, day)
        again = issue is not None and ((issue.before and day <= up) or (not issue.given and self._changed(d, issue)))
        with self._lock:
            being_made = (d.id, day) in self._jobs  # again, for Show now
        if issue is None or being_made or again:
            try:
                issue = self._make(d, day).result(self._wait if wait is None else wait)
            except TimeoutError:
                if issue is None:
                    log.warning("%s: the page for %s is not made yet", d.name, day)
                    with self._lock:
                        if self._late.get(d.id) == day or (d.id, day) in self._failed:
                            return Offer("failed", until)
                        self._late[d.id] = day
                    return Offer("late", now + SOON)
            except Exception:  # logged where it happened
                if issue is None:
                    return Offer("failed", until)
        self._give(issue)
        return Offer("page", until, issue)

    def _day(self, d: Device, now: float, early: float = EARLY) -> tuple[date, date]:
        """The day whose page a frame that asks now gets, and the day whose page is due. The first is later when it is
        today's and has not gone up yet, but there is no other page, or it was made before its time."""
        up, today = day_at(now, d.morning.time, early), datetime.fromtimestamp(now).date()
        if today <= up:
            return up, up
        first = self._ready(d, today)
        with self._lock:
            on_it = (d.id, today) in self._asked or (first is not None and (first.before or first.given))
        return (today if on_it or self._ready(d, up) is None else up), up

    def _changed(self, d: Device, issue: Issue) -> bool:
        return issue.settings != self._settings(d)

    def again(self, d: Device) -> Callable[[], Issue | None]:
        """Show now: starts making today's page again, with what people changed since. Answers how to wait for it: None
        when there is no page at all, and today's as it was when it cannot be made again."""
        now = self._clock()
        day = max(day_at(now, d.morning.time), datetime.fromtimestamp(now).date())
        with self._lock:
            self._asked.add((d.id, day))
            job = self._make(d, day, again=True)
        job.add_done_callback(lambda _: self._asked.discard((d.id, day)))

        def wait() -> Issue | None:
            try:
                issue = job.result(SHOW_WAIT)
            except Exception:  # or it takes too long
                issue = self._ready(d, day)
            if issue:
                self._give(issue)
            return issue

        return wait

    def latest(self, d: Device) -> Issue | None:
        with self._lock:
            return next(reversed(self._issues.get(d.id, [])), None)

    def find(self, id_: str) -> Issue | None:
        with self._lock:
            return next((i for issues in self._issues.values() for i in issues if i.id == id_), None)

    def _ready(self, d: Device, day: date) -> Issue | None:
        panel = panel_of(d)
        with self._lock:
            for i in reversed(self._issues.get(d.id, [])):
                if i.day == day:
                    return i if panel and i.fits(panel) and self.path(i).is_file() else None
        return None

    def _give(self, issue: Issue) -> None:
        with self._lock:
            if not issue.given:
                issue.given = True
                self._save()

    def _settings(self, d: Device) -> str:
        what = [d.morning.to_dict(), d.player.has("special_days"), str(d.player.orientation)]
        return hashlib.sha256(json.dumps(what, sort_keys=True).encode()).hexdigest()[:16]

    # ---- making one ----

    def _make(self, d: Device, day: date, again: bool = False) -> Future[Issue]:
        """One at a time for a frame and a day; whoever asks meanwhile gets the same one."""
        key = (d.id, day)
        with self._lock:
            job = self._jobs.get(key)
            if job is None or again:
                job = self._jobs[key] = self._pool.submit(self._work, d, day, again)
                job.add_done_callback(lambda j: self._done(key, j))
            return job

    def _done(self, key: tuple[str, date], job: Future[Issue]) -> None:
        with self._lock:
            if self._jobs.get(key) is job:
                del self._jobs[key]

    def _work(self, d: Device, day: date, again: bool) -> Issue:
        links = d.morning.calendars
        try:
            return self._print(d, day, again)
        finally:
            self.forget_calendars(links)  # if they, or the frame, were removed meanwhile

    def _print(self, d: Device, day: date, again: bool) -> Issue:
        try:
            before = day_at(self._clock(), d.morning.time, self._lead()) < day
            panel, settings = panel_of(d), self._settings(d)
            if panel is None:
                raise ValueError("the size of its panel is not known")
            edition, photo = self._edition(d, day, panel, d.morning)
            image = self._draw(edition, panel, d.name)
            issue = Issue(
                secrets.token_hex(10),
                day,
                self._clock(),
                (panel.width, panel.height),
                panel.inks,
                settings,
                before=before,
                trouble=list(edition.trouble),
            )
            self._dir.mkdir(parents=True, exist_ok=True)
            tmp = self._dir / f"{issue.id}.tmp"
            image.save(tmp, "PNG")
            os.replace(tmp, self.path(issue))
        except Exception:
            log.exception("%s: cannot make the page for %s", d.name, day)
            with self._lock:
                self._failed = {k: t for k, t in self._failed.items() if k[1] >= day} | {(d.id, day): self._clock()}
            raise
        with self._lock:
            if not any(x is d for x in self._devices.all()):
                self.path(issue).unlink(missing_ok=True)
                raise Gone(d.id)
            issues = self._issues.setdefault(d.id, [])
            old = next((i for i in issues if i.day == day), None)
            stays = old and old.given and old.fits(panel) and (before or not old.before)
            if old and stays and not again:  # a frame took it meanwhile
                self.path(issue).unlink(missing_ok=True)
                return old
            issue.given = old is not None and old.before and old.given  # a frame shows this day already: never go back
            kept = [i for i in issues if i.day != day][1 - KEEP :]
            for i in issues:
                if i not in kept:
                    self.path(i).unlink(missing_ok=True)
            self._issues[d.id] = sorted([*kept, issue], key=lambda i: i.day)
            if photo:
                self._photos[d.id] = [*(p for p in self._photos.get(d.id, []) if p != photo), photo][-REMEMBER:]
            self._failed.pop((d.id, day), None)
            self._save()
        log.info("%s: the page for %s is made", d.name, day)
        return issue

    def _the_sources(self) -> Any:
        if self.sources is None:
            from .sources import Sources

            self.sources = Sources(self._dir / "sources", self._clock)
        return self.sources

    def forget_calendars(self, links: Iterable[CalendarLink]) -> None:
        """Deletes what was kept from calendars that no frame has any more: removed, or with a new address."""
        used = {c.url for d in self._devices.all() for c in d.morning.calendars}
        for url in {c.url for c in links} - used:
            self._the_sources().kept.forget("ics " + url)

    def _edition(self, d: Device, day: date, panel: Panel, m: Morning) -> tuple[Edition, str]:
        """What goes on the page, and the key of its photo."""
        photo, key = self._photo(d, day, panel) if m.photo else (None, "")
        weather, events, old = self._sent(d.id)
        try:
            edition = self._the_sources().edition(
                day,
                calendars=m.calendars,
                language=m.language,
                place=m.place,
                latitude=m.latitude,
                longitude=m.longitude,
                occasions=self._occasions,
                pushed_weather=weather,
                pushed_events=events,
                photo=photo,
            )
        except Exception as e:  # its text can hold what is in a calendar
            log.error("%s: cannot gather what goes on the page: %s", d.name, type(e).__name__)
            made = datetime.fromtimestamp(self._clock()).astimezone()
            sorry = {"nb": "Dagens innhold kunne ikke hentes.", "en": "Today's content could not be fetched."}
            edition = Edition(day, made, m.language, m.place, photo=photo, trouble=[sorry[m.language]])
        if old:
            since = datetime.fromtimestamp(old)
            edition.trouble.append(
                f"Home Assistant har ikke sendt planer siden {since:%d.%m. kl. %H.%M}."
                if m.language == "nb"
                else f"Home Assistant has sent no plans since {since:%d.%m. %H:%M}."
            )
        if not d.player.has("special_days"):
            edition.special = []
        return edition, key

    def _draw(self, edition: Edition, panel: Panel, name: str) -> Image.Image:
        """A page without its photo is better than none."""
        render = self.render
        if render is None:
            from .page import render

            self.render = render
        try:
            return self._checked(render(edition, panel), panel)
        except Exception:
            if edition.photo is None:
                raise
            log.exception("%s: the page is made again without its photo", name)
            return self._checked(render(replace(edition, photo=None), panel), panel)

    @staticmethod
    def _checked(page: Page, panel: Panel) -> Image.Image:
        if page.image.size != (panel.width, panel.height):
            raise ValueError(f"the page is {page.image.size}, the panel {panel.width}x{panel.height}")
        if not ink.only_inks(page.image, panel.inks):
            raise ValueError("the page has other colours than the panel's inks")
        return page.image

    def _photo(self, d: Device, day: date, panel: Panel) -> tuple[Photo | None, str]:
        """The one of a few photos that will look best in these inks, and was not on a page lately."""
        from .art import suits

        rng = random.Random(f"{d.id} {day}")
        with self._lock:
            lately = self._photos.get(d.id, [])[-REMEMBER:]
        found = d.player.page_photos()
        fresh = [p for p in found if p.key not in lately]
        if not fresh:  # few photos: the ones it is longest since
            fresh = sorted(found, key=lambda p: lately.index(p.key))[: max(1, len(found) // 2)]
        best: tuple[float, Photo | None, str] = (-1.0, None, "")
        for p in rng.sample(fresh, min(LOOK_AT, len(fresh))):
            for path in p.paths:
                try:
                    score = suits(path, panel.inks)
                except Exception as e:  # gone or damaged
                    log.info("no picture for the page from %s: %r", path.name, e)
                    continue
                if score > best[0]:
                    best = (score, Photo(path, _title(p.title)), p.key)
                break
        return best[1], best[2]

    # ---- a picture of a page that is not made yet ----

    def preview(self, d: Device, m: Morning, day: date | None = None) -> Image.Image:
        """The next page as it would be now, in the colours of a real panel."""
        panel = panel_of(d) or (Panel(1600, 1200) if d.player.orientation == "landscape" else Panel(1200, 1600))
        day = day or day_at(self._clock(), m.time) + timedelta(days=1)
        try:
            edition, _ = self._edition(d, day, panel, m)
        finally:
            self.forget_calendars(m.calendars)  # those that were only tried
        return ink.as_seen(self._draw(edition, panel, d.name))

    def seen(self, issue: Issue) -> Image.Image:
        """A page that was made, in the colours of a real panel."""
        with Image.open(self.path(issue)) as im:
            return ink.as_seen(im)

    # ---- what Home Assistant sends ----

    def push(self, device: str, weather: Weather | None, events: list[Event] | None) -> None:
        """None: that part stays as it was."""
        now = self._clock()
        with self._lock:
            p = self._pushed.setdefault(device, Pushed())
            if weather is not None:
                p.weather, p.weather_at = weather, now
            if events is not None:
                p.events, p.events_at = events, now
            self._save()

    def _sent(self, device: str) -> tuple[Weather | None, list[Plan] | None, float]:
        """What was sent for this frame, else for every frame, without events that are too old. Last: since when none
        have come, though they come every hour, or 0."""
        with self._lock:
            sent = [p for p in (self._pushed.get(device), self._pushed.get("")) if p]
        weather = next((p.weather for p in sent if p.weather), None)
        at, events = next(((p.events_at, p.events) for p in sent if p.events is not None), (0.0, None))
        if events is None:
            return weather, None, 0.0
        age = self._clock() - at
        plans = [e.plan() for e in events] if age < PUSHED_EVENTS_FOR else None
        return weather, plans, at if age > PUSHES_STOPPED else 0.0

    # ---- made ahead ----

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="morning-pages", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(5.0)
        self._pool.shutdown(wait=False, cancel_futures=True)

    def look(self) -> None:
        """Something changed: see at once whether a page is to be made."""
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.ahead()
            except Exception:
                log.exception("the morning pages")
            self._wake.wait(CHECK)
            self._wake.clear()

    def _printing(self) -> list[Device]:
        return [d for d in self._devices.all() if d.has("morning_page") and panel_of(d) is not None]

    def _lead(self) -> float:
        """How long before the change the pages are made."""
        return EARLY + AHEAD + EACH * len(self._printing())

    def ahead(self) -> list[Future[Issue]]:
        """Starts the pages that are due."""
        now, lead, out = self._clock(), self._lead(), []
        for d in self._printing():
            day, up = self._day(d, now, lead)
            issue, last_call = self._ready(d, day), changes_at(day, d.morning.time) - FRESH
            if issue is None or (issue.before and day <= up):
                due = True
            elif issue.given:
                due = False
            else:
                due = self._changed(d, issue) or issue.made < last_call <= now
            if due and now - self._failed.get((d.id, day), 0.0) >= TRY_AGAIN:
                out.append(self._make(d, day))
        return out

    # ---- for the web UI ----

    def view(self, d: Device) -> dict[str, Any]:
        """Which page is up, when the next one comes, and what went wrong."""
        now, issue = self._clock(), self.latest(d)
        day = day_at(now, d.morning.time)
        with self._lock:
            failed = any(k[0] == d.id and k[1] >= day for k in self._failed)
        return {
            "next_at": changes_at(day + timedelta(days=1), d.morning.time),
            "id": issue.id if issue else None,
            "day": issue.day.isoformat() if issue else None,
            "made_at": issue.made if issue else None,
            "trouble": list(issue.trouble) if issue else [],
            "failed": failed,
        }


def _title(title: str) -> str:
    """A photo's title, unless it is only the name a camera gave the file."""
    plain = re.sub(_CAMERA, "", title)
    if re.fullmatch(r"\S*\d\S*", title.strip()):  # one word with a number in it
        return ""
    return title if re.search(r"[^\W\d_]{3,}", plain) else ""
