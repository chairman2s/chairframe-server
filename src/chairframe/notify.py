"""Notifications: short messages (from Home Assistant) shown over the art for a while (GLOSSARY.md).

The queue is pure logic with an injected clock. A notification waits until the frame asks what to show, so one
posted while the screen sleeps (the frame does not poll then) appears when it wakes, with its full time.
"""

from __future__ import annotations

import hashlib
import itertools
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_WAITING = 5
DEFAULT_SECONDS = 60.0
MIN_SECONDS, MAX_SECONDS = 5.0, 3600.0

REMINDER = "reminder-"  # how the tags of the family calendar's reminders start (family/reminders.py)

_counter = itertools.count(1)
_salt = secrets.token_bytes(16)  # so that nobody can try out what a picture's name would be


class QueueFull(Exception):
    pass


@dataclass(slots=True)
class Note:
    message: str
    title: str = ""
    seconds: float = DEFAULT_SECONDS
    urgent: bool = False
    tag: str = ""  # set by the sender to replace or clear it later; otherwise one is made up
    posted_at: float = 0.0
    shown_at: float | None = None
    picture: bytes | None = None  # shown instead of the art (a doorbell snapshot)
    serial: int = field(default_factory=lambda: next(_counter))

    @property
    def ends_at(self) -> float | None:
        return None if self.shown_at is None else self.shown_at + self.seconds

    @property
    def look(self) -> str:
        """Names its picture: changes when its text does."""
        h = hashlib.sha256(f"{self.serial}\0{self.title}\0{self.message}".encode())
        h.update(_salt + (self.picture or b""))
        return h.hexdigest()[:20]


class Notes:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._showing: Note | None = None
        self._waiting: list[Note] = []

    def post(
        self,
        message: str,
        *,
        title: str = "",
        seconds: float = DEFAULT_SECONDS,
        urgent: bool = False,
        tag: str = "",
        picture: bytes | None = None,
    ) -> tuple[Note, int]:
        """Queues a notification; (it, its place: 0 = showing now or replacing the one showing, 1 = next, ...).
        One with the tag of a queued or showing one replaces it in place (a showing one keeps its time)."""
        seconds = max(MIN_SECONDS, min(MAX_SECONDS, float(seconds)))
        with self._lock:
            self._expire()
            now = self._clock()
            note = Note(message, title, seconds, urgent, tag or f"n{next(_counter)}", now, picture=picture)
            if self._showing and self._showing.tag == note.tag:
                note.shown_at = self._showing.shown_at
                self._showing = note
                return note, 0
            for i, w in enumerate(self._waiting):
                if w.tag == note.tag:
                    self._waiting[i] = note
                    return note, i + 1
            if len(self._waiting) >= MAX_WAITING:
                raise QueueFull
            if urgent:  # ahead of the ones that are not
                i = next((i for i, w in enumerate(self._waiting) if not w.urgent), len(self._waiting))
                self._waiting.insert(i, note)
                return note, i + 1
            self._waiting.append(note)
            return note, len(self._waiting)

    def clear(self, tag: str | None = None) -> int:
        """Removes the one with this tag (showing or waiting), or all of them. How many went."""
        with self._lock:
            before = len(self._waiting) + (self._showing is not None)
            if tag is None:
                self._showing, self._waiting = None, []
            else:
                if self._showing and self._showing.tag == tag:
                    self._showing = None
                self._waiting = [w for w in self._waiting if w.tag != tag]
            return before - len(self._waiting) - (self._showing is not None)

    def clear_reminders(self) -> None:
        with self._lock:
            if self._showing and self._showing.tag.startswith(REMINDER):
                self._showing = None
            self._waiting = [w for w in self._waiting if not w.tag.startswith(REMINDER)]

    def dismiss(self) -> Note | None:
        """Ends the one showing now (a hand on next/previous)."""
        with self._lock:
            note, self._showing = self._showing, None
            return note

    def showing(self, *, start: bool = False) -> Note | None:
        """The one on screen now. With start (the frame is asking, so its screen is on), the next waiting one
        starts when none shows."""
        with self._lock:
            self._expire()
            if self._showing is None and start and self._waiting:
                self._showing = self._waiting.pop(0)
                self._showing.shown_at = self._clock()
            return self._showing

    def seconds_until_done(self, tag: str) -> float:
        """How long until the one with this tag has shown, counting the one showing and those ahead of it."""
        with self._lock:
            self._expire()
            total = 0.0
            if self._showing is not None:
                total += max(0.0, (self._showing.ends_at or self._clock()) - self._clock())
                if self._showing.tag == tag:
                    return total
            for w in self._waiting:
                total += w.seconds
                if w.tag == tag:
                    break
            return total

    def waiting(self) -> list[Note]:
        with self._lock:
            self._expire()
            return list(self._waiting)

    def _expire(self) -> None:
        s = self._showing
        if s is not None and s.shown_at is not None and s.shown_at > self._clock():
            s.shown_at = self._clock()  # the clock was ahead: else it would stay until then
        if s is not None and s.ends_at is not None and self._clock() >= s.ends_at:
            self._showing = None
