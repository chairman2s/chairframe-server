"""Occasions, the special days of GLOSSARY.md (birthdays, 17. mai, Advent Sundays, ...): on such a day the frame
shows only that day's own pictures and scenes, from midnight to midnight.

An occasion has a date rule, and shows an album of the library, a scene the server draws (scenes/), or both.
Norwegian holidays and special days are built in, the movable ones (Easter, Advent, ...) worked out each year;
people add their own (birthdays, anniversaries). On other days an occasion's album stays out of the cycle.

Date rules (strings, so they save as they are):
    "MM-DD"           the same date every year ("05-17")
    "easter+N"        N days after Easter Sunday, or before with "easter-N"
    "advent:N"        the Nth Sunday in Advent (1-4)
    "sunday:M:N"      the Nth Sunday of month M ("sunday:2:2": Mother's Day in Norway)

Scenes are made ahead (MAKE_AHEAD_DAYS) by a background thread, one at a time, nearest first, into
cache/occ/{vid,img}/<key>.*. The choices are saved in data/occasions.json.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import scenes
from .config import Config
from .models import Kind, Rendition

log = logging.getLogger(__name__)

MAKE_AHEAD_DAYS = 6
PREVIEW_SECONDS = 15 * 60
KEEP_DAYS = 2  # a made scene stays this long after its day (the cache is small; a late frame still finds it)
CHECK_SECONDS = 600.0
FORMAT = 1
CACHE = "occ"
_RULE = re.compile(r"^(\d\d)-(\d\d)$|^easter([+-]\d+)$|^advent:([1-4])$|^sunday:(\d{1,2}):([1-5])$")


class BadOccasion(ValueError):
    pass


def easter(year: int) -> date:
    """Easter Sunday (Gregorian; the anonymous algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def valid_rule(rule: str) -> bool:
    m = _RULE.match(rule)
    if not m:
        return False
    if m.group(1):
        try:
            date(2024, int(m.group(1)), int(m.group(2)))  # a leap year: 29 February is allowed
        except ValueError:
            return False
    return not (m.group(5) and not 1 <= int(m.group(5)) <= 12)


def on(rule: str, year: int) -> date | None:
    """The day the rule falls on in this year (None: not this year, as 29 February in most years)."""
    m = _RULE.match(rule)
    if not m:
        return None
    if m.group(1):
        try:
            return date(year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    if m.group(3):
        return easter(year) + timedelta(days=int(m.group(3)))
    if m.group(4):
        christmas = date(year, 12, 25)
        fourth = christmas - timedelta(days=(christmas.weekday() + 1) % 7 or 7)  # the last Sunday before it
        return fourth - timedelta(weeks=4 - int(m.group(4)))
    month, n = int(m.group(5)), int(m.group(6))
    first = date(year, month, 1)
    sunday = first + timedelta(days=(6 - first.weekday()) % 7)
    d = sunday + timedelta(weeks=n - 1)
    return d if d.month == month else None


def next_on(rule: str, today: date) -> date | None:
    for year in (today.year, today.year + 1, today.year + 2, today.year + 3, today.year + 4):
        d = on(rule, year)
        if d is not None and d >= today:
            return d
    return None


@dataclass(slots=True)
class Occasion:
    id: str
    name: str
    rule: str
    scene: str | None = None
    album: str | None = None
    enabled: bool = True
    builtin: bool = False
    born: int | None = None  # birthdays: the year, for the age

    def age(self, day: date) -> int | None:
        return day.year - self.born if self.born and day.year >= self.born else None

    def context(self, day: date) -> scenes.Context:
        m = _RULE.match(self.rule)
        number = int(m.group(4)) if m and m.group(4) else None
        return scenes.Context(day=day, name=self.name, age=self.age(day), number=number)


# Norwegian holidays and special days. Ids are fixed: what people change is saved by id.
BUILTIN = [
    Occasion("nyttarsdag", "Nyttårsdag", "01-01"),
    Occasion("morsdag", "Morsdag", "sunday:2:2"),
    Occasion("valentin", "Valentinsdag", "02-14"),
    Occasion("palmesondag", "Palmesøndag", "easter-7"),
    Occasion("skjaertorsdag", "Skjærtorsdag", "easter-3"),
    Occasion("langfredag", "Langfredag", "easter-2"),
    Occasion("paskedag1", "1. påskedag", "easter+0"),
    Occasion("paskedag2", "2. påskedag", "easter+1"),
    Occasion("1mai", "1. mai", "05-01"),
    Occasion("17mai", "17. mai", "05-17", scene="flags"),
    Occasion("kristihimmelfart", "Kristi himmelfartsdag", "easter+39"),
    Occasion("pinsedag1", "1. pinsedag", "easter+49"),
    Occasion("pinsedag2", "2. pinsedag", "easter+50"),
    Occasion("sankthans", "Sankthansaften", "06-23"),
    Occasion("halloween", "Halloween", "10-31"),
    Occasion("farsdag", "Farsdag", "sunday:11:2"),
    Occasion("advent1", "1. søndag i advent", "advent:1", scene="advent"),
    Occasion("advent2", "2. søndag i advent", "advent:2", scene="advent"),
    Occasion("advent3", "3. søndag i advent", "advent:3", scene="advent"),
    Occasion("advent4", "4. søndag i advent", "advent:4", scene="advent"),
    Occasion("lillejulaften", "Lille julaften", "12-23"),
    Occasion("julaften", "Julaften", "12-24", scene="christmas"),
    Occasion("juledag1", "1. juledag", "12-25", scene="christmas"),
    Occasion("juledag2", "2. juledag", "12-26"),
    Occasion("nyttarsaften", "Nyttårsaften", "12-31", scene="fireworks"),
]
for _o in BUILTIN:
    _o.builtin = True
_CHANGEABLE = ("name", "rule", "scene", "album", "enabled", "born")


@dataclass(slots=True)
class Made:
    """A scene made (or being made, or failed) for one occasion's day."""

    occasion: str
    day: date
    scene: str
    key: str
    rendition: Rendition | None = None
    error: str | None = None


@dataclass(slots=True)
class _Preview:
    occasion: str
    until: float


class Occasions:
    def __init__(
        self, config: Config, *, clock: Callable[[], float] = time.time, today: Callable[[], date] | None = None
    ) -> None:
        self.config, self._clock = config, clock
        self._today = today or (lambda: datetime.fromtimestamp(self._clock()).date())  # the server's local time (TZ)
        self._lock = threading.RLock()
        self._items: dict[str, Occasion] = {o.id: replace(o) for o in BUILTIN}
        self._made: dict[str, Made] = {}  # by key
        self._working: str | None = None
        self._preview: _Preview | None = None
        self.version = 0  # goes up when what plays may have changed
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- what people choose ----

    @property
    def _path(self) -> Path:
        return self.config.data_dir / "occasions.json"

    def load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = None
        except (OSError, ValueError) as e:
            log.warning("ignoring unreadable %s: %s", self._path, e)
            data = None
        with self._lock:
            if data and data.get("format") == FORMAT:
                for d in data.get("builtin", []):
                    o = self._items.get(d.get("id", ""))
                    if o is not None and o.builtin:
                        for k in ("scene", "album", "enabled"):
                            if k in d:
                                setattr(o, k, d[k])
                for d in data.get("own", []):
                    try:
                        o = Occasion(**{k: d[k] for k in ("id", "name", "rule", *_CHANGEABLE[2:]) if k in d})
                    except TypeError:
                        continue
                    if valid_rule(o.rule):
                        self._items[o.id] = o
            self._found_made()
            self.version += 1

    def save(self) -> None:
        with self._lock:
            default = {o.id: o for o in BUILTIN}
            builtin = []
            for o in self._items.values():
                if o.builtin:
                    d = default[o.id]
                    if (o.scene, o.album, o.enabled) != (d.scene, d.album, d.enabled):
                        builtin.append({"id": o.id, "scene": o.scene, "album": o.album, "enabled": o.enabled})
            own = [asdict(o) for o in self._items.values() if not o.builtin]
            data = {"format": FORMAT, "builtin": builtin, "own": own}
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self._path)

    def _changed(self) -> None:
        self.version += 1
        try:
            self.save()
        except OSError as e:
            log.error("cannot save the occasions: %s", e)
        self._wake.set()

    def _check(self, o: Occasion) -> None:
        if not o.name.strip():
            raise BadOccasion("an occasion needs a name")
        if not valid_rule(o.rule):
            raise BadOccasion(f"not a date this server understands: {o.rule!r}")
        if o.scene is not None and o.scene not in scenes.all_scenes():
            raise BadOccasion(f"no scene called {o.scene!r}")
        if o.born is not None and not 1900 <= o.born <= self._today().year:
            raise BadOccasion("the year of birth is not a year that has been")

    def add(
        self, name: str, rule: str, *, scene: str | None = None, album: str | None = None, born: int | None = None
    ) -> Occasion:
        o = Occasion("o" + secrets.token_hex(5), name.strip(), rule, scene or None, album or None, True, False, born)
        self._check(o)
        with self._lock:
            self._items[o.id] = o
            self._changed()
        return o

    def update(self, oid: str, **changes: Any) -> Occasion:
        with self._lock:
            o = self._items.get(oid)
            if o is None:
                raise KeyError(oid)
            allowed = ("scene", "album", "enabled") if o.builtin else _CHANGEABLE
            bad = [k for k in changes if k not in allowed]
            if bad:
                raise BadOccasion(f"cannot change {', '.join(bad)} of a built-in day")
            new = replace(o, **changes)
            if isinstance(new.name, str):
                new.name = new.name.strip()
            new.scene, new.album = new.scene or None, new.album or None
            self._check(new)
            self._items[oid] = new
            self._changed()
            return new

    def delete(self, oid: str) -> None:
        with self._lock:
            o = self._items.get(oid)
            if o is None:
                raise KeyError(oid)
            if o.builtin:
                raise BadOccasion("built-in days can be switched off, not deleted")
            del self._items[oid]
            if self._preview and self._preview.occasion == oid:
                self._preview = None
            self._changed()

    def preview(self, oid: str | None) -> None:
        """Shows this occasion now, for PREVIEW_SECONDS, as if it were its day (None: stop)."""
        with self._lock:
            if oid is not None and oid not in self._items:
                raise KeyError(oid)
            self._preview = _Preview(oid, self._clock() + PREVIEW_SECONDS) if oid else None
            self.version += 1
            self._wake.set()

    # ---- what plays ----

    def _active_preview(self) -> _Preview | None:
        p = self._preview
        if p is not None and self._clock() >= p.until:
            self._preview = p = None
            self.version += 1
        return p

    def today(self) -> list[tuple[Occasion, date]]:
        """The occasions showing now, with the day they are drawn for: today's, or the one being previewed."""
        with self._lock:
            day = self._today()
            p = self._active_preview()
            if p is not None:
                o = self._items[p.occasion]
                return [(o, next_on(o.rule, day) or day)]
            return [(o, day) for o in self._items.values() if o.enabled and on(o.rule, day.year) == day]

    def state(self) -> tuple[int, date, str | None]:
        """Changes whenever what plays may change (the cycle syncs then)."""
        with self._lock:
            p = self._active_preview()
            return self.version, self._today(), p.occasion if p else None

    def claimed_albums(self) -> set[str]:
        """Albums that belong to an occasion: out of the cycle on other days."""
        with self._lock:
            return {o.album for o in self._items.values() if o.enabled and o.album}

    def album_owners(self) -> dict[str, str]:
        """Album -> the name of the (first) occasion it belongs to."""
        with self._lock:
            out: dict[str, str] = {}
            for o in self._items.values():
                if o.enabled and o.album:
                    out.setdefault(o.album, o.name)
            return out

    def scene_for(self, o: Occasion, day: date) -> Rendition | None:
        if not o.scene or o.scene not in scenes.all_scenes():
            return None
        with self._lock:
            m = self._made.get(scenes.key(o.scene, o.context(day)))
            return m.rendition if m else None

    # ---- what the web UI reads ----

    def describe(self, albums: list[str]) -> dict[str, Any]:
        today = self._today()
        with self._lock:
            showing = {o.id for o, _ in self.today()}
            p = self._active_preview()
            items = []
            for o in self._items.values():
                nxt = next_on(o.rule, today)
                scene_state = None
                if o.scene and o.scene in scenes.all_scenes() and nxt is not None:
                    k = scenes.key(o.scene, o.context(nxt))
                    m = self._made.get(k)
                    scene_state = (
                        "ready"
                        if m and m.rendition
                        else "making"
                        if self._working == k
                        else "failed"
                        if m and m.error
                        else "later"
                    )
                    if scene_state == "later" and (nxt - today).days <= MAKE_AHEAD_DAYS:
                        scene_state = "waiting"
                    if scene_state == "later" and p and p.occasion == o.id:
                        scene_state = "waiting"
                items.append(
                    {
                        **asdict(o),
                        "next": nxt.isoformat() if nxt else None,
                        "age": o.age(nxt) if nxt else None,
                        "showing": o.id in showing,
                        "scene_state": scene_state,
                        "scene_error": (m.error if scene_state == "failed" and m else None) if o.scene else None,
                    }
                )
        items.sort(key=lambda i: (i["next"] or "9999", i["name"].lower()))
        return {
            "today": today.isoformat(),
            "preview": {"id": p.occasion, "until": p.until} if p else None,
            "scenes": scenes.describe(),
            "albums": albums,
            "occasions": items,
        }

    # ---- making scenes ----

    def _wanted(self) -> list[tuple[Occasion, date, str]]:
        """(occasion, day, key) of the scenes needed soon, nearest first."""
        today = self._today()
        want: list[tuple[Occasion, date, str]] = []
        with self._lock:
            p = self._active_preview()
            for o in self._items.values():
                if not o.scene or o.scene not in scenes.all_scenes():
                    continue
                if not o.enabled and not (p and p.occasion == o.id):
                    continue
                d = next_on(o.rule, today)
                if d is None:
                    continue
                if (d - today).days <= MAKE_AHEAD_DAYS or (p and p.occasion == o.id):
                    want.append((o, d, scenes.key(o.scene, o.context(d))))
        want.sort(key=lambda w: (not (p and p.occasion == w[0].id), w[1]))  # a preview first
        return want

    def _dir(self) -> Path:
        return self.config.cache_dir / CACHE

    def _found_made(self) -> None:
        """Scenes already on disk (from before a restart)."""
        vid = self._dir() / "vid"
        if not vid.is_dir():
            return
        for p in vid.glob("*.mp4"):
            key = p.stem
            poster = self._dir() / "img" / f"{key}.poster.jpg"
            if key not in self._made and poster.is_file():
                rel = f"{CACHE}/vid/{p.name}"
                self._made[key] = Made(
                    "", date.min, "", key, Rendition(Kind.VIDEO, rel, p.stat().st_size, f"{CACHE}/img/{poster.name}")
                )

    def make_pending(self, maker: Callable[..., Rendition] = scenes.make) -> bool:
        """Makes the nearest scene still missing; False when none is. (The thread calls this; tests too.)"""
        for o, d, key in self._wanted():
            with self._lock:
                m = self._made.get(key)
                if m is not None and (m.rendition or m.error):
                    continue
                self._working = key
            log.info("making the scene %s for %s (%s)", o.scene, o.name, d)
            started = time.monotonic()
            try:
                r = maker(o.scene, o.context(d), self._dir(), key, self.config.nice, self._stop.is_set)
                r = Rendition(r.kind, f"{CACHE}/{r.file}", r.size, f"{CACHE}/{r.poster}" if r.poster else None)
                made = Made(o.id, d, o.scene or "", key, r)
                log.info("made the scene %s for %s in %.0f s", o.scene, o.name, time.monotonic() - started)
            except scenes.Stopped:
                with self._lock:
                    self._working = None
                return False
            except Exception as e:  # a bug in a scene must not stop the others
                log.exception("the scene %s for %s failed", o.scene, o.name)
                made = Made(o.id, d, o.scene or "", key, error=str(e) or type(e).__name__)
            with self._lock:
                self._made[key] = made
                self._working = None
                self.version += 1
            return True
        self._clean()
        return False

    def _clean(self) -> None:
        """Deletes made scenes no longer wanted (their day is KEEP_DAYS past, or the occasion changed)."""
        today = self._today()
        with self._lock:
            keep = {k for _, _, k in self._wanted()}
            for o in self._items.values():  # today's and the last few days' stay
                if o.scene and o.scene in scenes.all_scenes():
                    for back in range(KEEP_DAYS + 1):
                        d = today - timedelta(days=back)
                        if on(o.rule, d.year) == d:
                            keep.add(scenes.key(o.scene, o.context(d)))
            gone = [k for k in self._made if k not in keep]
            for k in gone:
                m = self._made.pop(k)
                if m.rendition:
                    for rel in (m.rendition.file, m.rendition.poster):
                        if rel:
                            (self.config.cache_dir / rel).unlink(missing_ok=True)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="occasions", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                busy = self.make_pending()
            except Exception:
                log.exception("occasions")
                busy = False
            if not busy:
                self._wake.wait(CHECK_SECONDS)
                self._wake.clear()

    def poke(self) -> None:
        self._wake.set()
