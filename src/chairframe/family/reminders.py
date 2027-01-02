"""Telling people about an event before it begins (docs/family-more.md).

Reminders(store, clock).upcoming()      what comes in the next 24 hours, for GET /reminders
reminders.frames = f                    the frames that show pictures, asked for each time (app.py)
reminders.start(), stop()               puts each one in the frames' notification queues, at its time
reminders.step() -> seconds             one look, and how long until the next: all there is to it, for tests

Nothing is planned ahead: each look works out from the calendar as it is now what was due in the last ten minutes, and
leaves out what is written down as told. So it does not matter whether the server was away, the event was moved a moment
ago, or the clock was changed. A reminder is known by its event, that event's time and its own time: an edit of the
title does not make it a new one, a move does.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from typing import Any, Protocol

from ..notify import REMINDER
from . import recur
from .store import Store

log = logging.getLogger(__name__)

LATE = 600.0  # seconds: after this it is too late to tell
AHEAD = 86_400.0
MOST = 40_320  # minutes before the start
MORNING = clock_time(9)  # what an all-day event is counted from
SHOWN_SECONDS = 120.0  # on a frame
KEEP = 7 * 86_400  # what was told
LOOK = 30.0  # seconds between looks at most: the clock may be set while we wait
WATCH = 1.0  # between looks while one waits on a frame

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS reminded (key TEXT NOT NULL, frame TEXT NOT NULL, at REAL NOT NULL,"
    " shown INTEGER NOT NULL, PRIMARY KEY (key, frame)) WITHOUT ROWID"
)
_WORDS = {
    "en": {"days": ("Today", "Tomorrow"), "in": "In {} days"},
    "nb": {"days": ("I dag", "I morgen"), "in": "Om {} dager"},
}


@dataclass(frozen=True, slots=True)
class Reminder:
    key: str  # the same as long as it is the same reminder
    at: float  # Unix seconds
    id: str  # the occurrence's, as in /view
    title: str
    start: str  # in the household's zone, or a date
    location: str
    people: tuple[str, ...]
    minutes: int
    until: float  # one that waits for a dark screen is worth showing so long: the start; all day, the first day

    def shown(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "id": self.id,
            "title": self.title,
            "start": self.start,
            "people": list(self.people),
            "key": self.key,
            "minutes": self.minutes,
            "location": self.location,
        }


class Frame(Protocol):
    """A frame's notification queue."""

    id: str

    def post(self, tag: str, title: str, message: str, seconds: float) -> bool:
        """False: it has no room now."""
        ...

    def waiting(self, tag: str) -> bool:
        """It has not been on the screen yet."""
        ...

    def showing(self, tag: str) -> bool:
        """It is on the screen now."""
        ...

    def clear(self, tag: str) -> None: ...


class Reminders:
    def __init__(self, store: Store, clock: Callable[[], float] = time.time) -> None:
        self._store, self._clock = store, clock
        self.frames: Callable[[], Iterable[Frame]] = lambda: ()
        self._lock = threading.Lock()  # one look at a time
        self._looked = 0.0
        self._made_of: tuple[Any, ...] = ()
        self._events: list[tuple[str, str, dict[str, Any], recur.Expanded]] = []
        # (reminder, frame) that wait on a frame -> its time, and what it says there
        self._posted: dict[tuple[str, str], tuple[float, str]] = {}
        self._on: dict[tuple[str, str], float] = {}  # those that are on a screen now -> their time
        self._waits_for: dict[str, tuple[str, str]] = {}  # those reminders -> the occurrence and its start
        self._bell, self._stopping = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        with store.transaction() as db:
            db.execute(_SCHEMA)
            # The queues are not kept: what waited in one when the server stopped is told again, if it is not too late.
            db.execute("DELETE FROM reminded WHERE NOT shown")
        store.listen(self._bell.set)

    # ---- what is due when ----

    def upcoming(self) -> list[dict[str, Any]]:
        """Also those of the last ten minutes, for one who was away."""
        now = self._clock()
        return [r.shown() for r in self.between(now - LATE, now + AHEAD)]

    def between(self, a: float, b: float) -> list[Reminder]:
        """Those after a, until b, by time."""
        store = self._store
        with store.reading():
            tz = store.settings()["tz"]
            home = recur.zone(tz)
            first = datetime.fromtimestamp(a, home).replace(tzinfo=None, hour=0, minute=0) - 2 * recur.DAY
            last = datetime.fromtimestamp(b, home).replace(tzinfo=None) + timedelta(minutes=MOST) + 2 * recur.DAY
            people = store.all("people")
            out = {}
            for key, origin, fields, event in self._with_reminders(tz):
                for occ in event.window(first, last):
                    minutes = _minutes(occ.change.get("remind", fields.get("remind")))
                    for m in minutes:
                        at = _before(occ, m, tz)
                        if a < at <= b:
                            r = _reminder(key, origin, fields, occ, m, at, tz, people)
                            out[r.key] = r
        return sorted(out.values(), key=lambda r: (r.at, r.start, r.title, r.key))

    def _with_reminders(self, tz: str) -> list[tuple[str, str, dict[str, Any], recur.Expanded]]:
        """The events that have any. Holding the store."""
        store = self._store
        made_of = (tz, *store.changed("events", "overrides"))
        if made_of != self._made_of:
            asked = {k[:-11] for k, o in store.all("overrides").items() if o.get("remind")}
            # "This and all later dates" gives the dates to another event: what was told of them stays told.
            with store.transaction() as db:
                came_from = dict(
                    db.execute("SELECT dest, event FROM splits UNION SELECT dest, event FROM became").fetchall()
                )
            self._events = [
                (key, _origin(key, came_from), fields, event)
                for key, fields in store.all("events").items()
                if (fields.get("remind") or key in asked) and (event := self._made_ready(key, fields, tz))
            ]
            self._made_of = made_of
        return self._events

    def _made_ready(self, key: str, fields: dict[str, Any], tz: str) -> recur.Expanded | None:
        try:
            return recur.Expanded(fields, self._store.overrides(key), tz)
        except Exception:  # the others are told all the same
            log.exception("the family calendar's reminders: event %s cannot be used", key)
            return None

    # ---- telling the frames ----

    def step(self) -> float:
        """Tells what is due, takes back what is not true any more, and says how long until the next look."""
        with self._lock:
            now = self._clock()
            frames = {frame.id: frame for frame in self.frames()}
            self._look_after(frames, now)
            if now < self._looked - 1 and self._store.sure():
                # The clock was ahead: what was told then was not due yet, and is told again at its time.
                with self._store.transaction() as db:
                    db.execute("DELETE FROM reminded WHERE at > ?", (now,))
            self._looked = now
            soon = self.between(now - LATE, now + LOOK)
            missing = self._tell([r for r in soon if r.at <= now], frames, now)
            wait = min((r.at - now for r in soon if r.at > now), default=LOOK)
            return max(0.05, min(wait, WATCH if self._posted or missing else LOOK))

    def _tell(self, due: list[Reminder], frames: dict[str, Frame], now: float) -> bool:
        """Whether some frame had no room."""
        if not due or not frames:
            return False
        with self._store.transaction() as db:
            told = set(db.execute("SELECT key, frame FROM reminded WHERE at > ?", (now - 2 * LATE,)).fetchall())
        todo = [(r, frame) for r in due for frame in frames.values() if (r.key, frame.id) not in told]
        missing = False
        newest = {(r.id, r.start): r for r in due}  # by time: the last one counts
        for r, frame in todo:
            if newest[r.id, r.start] is not r:  # two of one event, both late: one is enough
                with self._store.transaction() as db:
                    db.execute("INSERT OR REPLACE INTO reminded VALUES (?, ?, ?, 1)", (r.key, frame.id, r.at))
                continue
            text = self._text(r, now)
            # Written down first: a server that dies between the two has told nobody, and tells it when it is back.
            with self._store.transaction() as db:
                if self._store.sure():
                    db.execute("DELETE FROM reminded WHERE at < ?", (now - KEEP,))
                db.execute("INSERT OR REPLACE INTO reminded VALUES (?, ?, ?, 0)", (r.key, frame.id, r.at))
            if frame.post(_tag(r.key), r.title or "…", text, SHOWN_SECONDS):
                self._posted[r.key, frame.id] = (r.at, r.title + "\n" + text)
                self._instead_of_earlier(r, frame)
            else:
                missing = True
                with self._store.transaction() as db:
                    db.execute("DELETE FROM reminded WHERE key = ? AND frame = ?", (r.key, frame.id))
        return missing

    def _instead_of_earlier(self, r: Reminder, frame: Frame) -> None:
        """An earlier one of the same event still waits for the screen: now there is no use in it."""
        for key, id_ in list(self._posted):
            if id_ == frame.id and key != r.key and self._waits_for.get(key) == (r.id, r.start):
                frame.clear(_tag(key))
                del self._posted[key, id_]
                with self._store.transaction() as db:
                    db.execute("UPDATE reminded SET shown = 1 WHERE key = ? AND frame = ?", (key, id_))
        self._waits_for = {k: v for k, v in self._waits_for.items() if any(k == key for key, _ in self._posted)}
        self._waits_for[r.key] = (r.id, r.start)

    def _look_after(self, frames: dict[str, Frame], now: float) -> None:
        """Those that wait on a frame, because its screen is off or another is showing, and those that it shows."""
        if not self._posted and not self._on:
            return
        first = min([at for at, _ in self._posted.values()] + list(self._on.values()))
        there = {r.key: r for r in self.between(first - 1, now)}
        due = {key: r for key, r in there.items() if now < max(r.at + LATE, r.until)}
        done, dropped = [], []
        for (key, id_), (at, said) in list(self._posted.items()):
            frame, r = frames.get(id_), due.get(key)
            if frame and frame.waiting(_tag(key)):
                if r is None:  # the event was moved or deleted, or has begun
                    frame.clear(_tag(key))
                    dropped.append((key, id_))
                elif (text := r.title + "\n" + self._text(r, now)) != said:
                    frame.post(_tag(key), r.title or "…", self._text(r, now), SHOWN_SECONDS)  # in its old place
                    self._posted[key, id_] = (at, text)
                continue
            done.append((key, id_))
            self._on[key, id_] = at
        for key, id_ in list(self._on):  # until it is over; at once when the event was deleted or moved
            frame = frames.get(id_)
            on = frame is not None and frame.showing(_tag(key))
            if frame and on and key not in there:
                frame.clear(_tag(key))
                on = False
            if not on:
                del self._on[key, id_]
        for one in done + dropped:
            del self._posted[one]
        if done or dropped:
            with self._store.transaction() as db:
                db.executemany("UPDATE reminded SET shown = 1 WHERE key = ? AND frame = ?", done)
                db.executemany("DELETE FROM reminded WHERE key = ? AND frame = ?", dropped)

    def _text(self, r: Reminder, now: float) -> str:
        settings = self._store.settings()
        words = _WORDS.get(settings["lang"], _WORDS["en"])
        today = datetime.fromtimestamp(now, recur.zone(settings["tz"])).date()
        days = (datetime.fromisoformat(r.start).date() - today).days
        day = words["days"][max(days, 0)] if days < 2 else words["in"].format(days)
        when = [day] if len(r.start) == 10 or days > 0 else []
        when += [r.start[11:]] if len(r.start) > 10 else []
        names = [p["name"] for key in r.people if (p := self._store.get("people", key))]
        return " · ".join(filter(None, [" ".join(when), r.location, ", ".join(names)]))

    # ---- by itself ----

    def start(self) -> None:
        if self._thread is None:
            self._stopping.clear()
            self._thread = threading.Thread(target=self._loop, name="family-reminders", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        self._bell.set()
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None
        try:
            with self._lock:  # what has been shown is not told again after a restart
                self._look_after({frame.id: frame for frame in self.frames()}, self._clock())
        except Exception:
            log.exception("the family calendar's reminders: not all is written down")

    def _loop(self) -> None:
        while not self._stopping.is_set():
            self._bell.clear()
            try:
                wait = self.step()
            except Exception:
                log.exception("the family calendar's reminders: a look failed")
                wait = LOOK
            self._bell.wait(wait)
            self._stopping.wait(0.2)  # many edits in a row are one


def _minutes(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    return [m for m in value if isinstance(m, int) and not isinstance(m, bool) and 0 <= m <= MOST]


def _before(occ: recur.Occurrence, minutes: int, tz: str) -> float:
    """Whole days are days on the wall clock: "a day before" is the same time of day, also when the clocks change in
    between. The rest is counted as it passes."""
    start = datetime.combine(occ.start, MORNING) if occ.all_day else occ.start
    days, rest = divmod(minutes, 1440)
    if occ.begins and not days:  # exactly, also in the hour that comes twice
        return occ.begins.timestamp() - rest * 60
    return _instant(start - days * recur.DAY, tz) - rest * 60


def _instant(at: datetime, tz: str) -> float:
    return at.replace(tzinfo=recur.zone(tz)).astimezone(UTC).timestamp()


def _reminder(
    key: str,
    origin: str,
    fields: dict[str, Any],
    occ: recur.Occurrence,
    minutes: int,
    at: float,
    tz: str,
    people: dict[str, Any],
) -> Reminder:
    start = recur.show(occ.start, occ.all_day)
    said = {name: occ.change.get(name, fields.get(name)) for name in ("title", "location", "people")}
    return Reminder(
        key=hashlib.sha256(f"{origin} {start} {int(at)}".encode()).hexdigest()[:20],
        at=at,
        id=f"{key}@{occ.date.isoformat()}" if occ.date else key,
        title=said["title"] or "",
        start=start,
        location=said["location"] or "",
        people=tuple(p for p in said["people"] or () if p in people),
        minutes=minutes,
        until=occ.begins.timestamp()
        if occ.begins
        else _instant(datetime.combine(occ.start, clock_time()) + recur.DAY, tz),
    )


def _origin(key: str, came_from: dict[str, str]) -> str:
    for _ in range(100):
        if key not in came_from:
            break
        key = came_from[key]
    return key


def _tag(key: str) -> str:
    return REMINDER + key
