"""What the sync and the services share (docs/family.md, Sync). No I/O here."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class ServiceDown(Exception):
    """Try again later: no network, a time-out, 429 or 5xx. `retry_after` in seconds when the service said so.
    `undone`: what we asked for was not done, for certain. Else it may have been, and only the answer is missing."""

    def __init__(self, message: str = "", retry_after: float | None = None, undone: bool = False) -> None:
        super().__init__(message)
        self.retry_after, self.undone = retry_after, undone


def undone(method: str, status: int = 0) -> bool:
    """Whether a request that failed changed nothing: it only reads, or the service says that it did not take it up
    (429: RFC 6585, 4; 503: RFC 9110, 15.6.4). A 500 or a 504 can come after the work was done."""
    return method in ("GET", "PROPFIND", "REPORT") or status in (429, 503)


class Denied(Exception):
    """The person must log in again."""


class Changed(Exception):
    """The event is not as we last saw it: read it, merge, try again. `gone`: it was deleted there. `left`: we deleted
    it ourselves, and it turned out to have been changed just before: as it was then."""

    def __init__(self, message: str = "", gone: bool = False, left: Remote | None = None) -> None:
        super().__init__(message)
        self.gone, self.left = gone, left


FIELDS = ("title", "start", "end", "all_day", "tz", "location", "notes", "rrule", "second")
OVERRIDE_FIELDS = ("title", "start", "end", "second", "location", "notes")


@dataclass(slots=True)
class Series:
    """One event, or a repeating one with its single-date changes: the form in which two sides are compared.

    Overrides hold only what differs from the series, by the date the occurrence had in the pattern (in `tz`).
    """

    title: str = ""
    start: str = ""  # YYYY-MM-DDTHH:MM in tz, or YYYY-MM-DD
    end: str = ""  # exclusive for all day
    all_day: bool = False
    tz: str = ""  # IANA; empty for all day
    location: str = ""
    notes: str = ""
    rrule: str = ""
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Of "start" and "end" those that are the second of a time that comes twice. A single date has its own `second`, a
    # series none (docs/family.md, The nights the clocks change)
    second: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Remote:
    """An event as a service has it."""

    remote_id: str
    etag: str = ""
    key: str | None = None  # ours, when it carries one
    uid: str = ""  # the iCalendar UID, the same in every service that got the same invitation
    updated: float = 0.0  # Unix seconds, by the service's clock
    deleted: bool = False
    series: Series | None = None
    raw: Any = None  # as the service gave it, for writing back what we do not understand
    untouched: bool = False  # the service itself says that nothing was done to it since it was made
    born: str = ""  # which of our creates made it: another one each time, and the same in a copy that a person makes
    mark: str = ""  # which of our creates made it, when we chose that before we sent it (`Service.creates`)
    # The revision of the hub when this was asked for (sync.py sets it). None: not a reading of its own
    asked: int | None = field(default=None, compare=False)


@dataclass(slots=True)
class Changes:
    items: list[Remote]
    token: str
    full: bool = False  # items is everything there is: what is not in it is gone


class Service(Protocol):
    """One linked calendar. Every method may raise ServiceDown or Denied.

    Functions that save something, None or set before `create` and `delete`:
    `creates`(mark, id): the next request makes an event that carries this (`Remote.mark`). Its id, when it is known.
    `made`(id, `Remote.born` or the mark): the service has answered that it made this one now, or that it is there from
    a create before (then without a mark). Called before the next request, as `used` is.
    `used`(id): what was made with that id for this key existed, and somebody has deleted it.
    `deletes`(): what was to be read before a delete has been, and the next request deletes the event.

    Set before `changes`:
    `doubted`: the events that we asked to be deleted without an answer, by id, as we knew them (`etag`).
    `still`(id): one of those is in a list, and nothing was done to it since. Called before the next request.
    `seen`(event): it has been read, and what was left to do of a change of ours is done. Called before the next
    request: the answer of `changes` may never come, when another event cannot be read."""

    made: Callable[[str, str], None] | None
    used: Callable[[str], None] | None
    deletes: Callable[[], None] | None
    creates: Callable[[str, str], None] | None
    doubted: dict[str, Remote]
    still: Callable[[str], None] | None
    seen: Callable[[Remote], None] | None

    def changes(self, token: str | None) -> Changes: ...

    def get(self, remote_id: str) -> Remote | None: ...

    def create(self, key: str, series: Series) -> Remote:
        """The same key again returns the event made the first time."""
        ...

    def update(self, remote: Remote, series: Series) -> Remote:
        """Raises Changed when remote.etag is no longer the event's."""
        ...

    def delete(self, remote: Remote) -> None:
        """Raises Changed like update; gone already is fine."""
        ...

    def fits(self, series: Series) -> str | None:
        """Why this service cannot hold it, in words for people; None: it can."""
        ...
