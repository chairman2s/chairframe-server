"""What the sync and the services share (docs/family.md, Sync). No I/O here."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, Protocol


class ServiceDown(Exception):
    """Try again later: no network, a time-out, 429 or 5xx. `retry_after` in seconds when the service said so.
    `undone`: what we asked for was not done, for certain. Else it may have been, and only the answer is missing."""

    def __init__(self, message: str = "", retry_after: float | None = None, undone: bool = False) -> None:
        super().__init__(message)
        self.retry_after, self.undone = retry_after, undone


class NotThere(ServiceDown):
    """The service does not know this one calendar. It may be a passing fault of the service: it is asked again."""


def undone(method: str, status: int = 0) -> bool:
    """Whether a request that failed changed nothing: it only reads, or the service says that it did not take it up
    (429: RFC 6585, 4; 503: RFC 9110, 15.6.4). A 500 or a 504 can come after the work was done."""
    return method in ("GET", "PROPFIND", "REPORT") or status in (429, 503)


def may_have_acted(method: str, status: int = 0) -> bool:
    """Whether a request changed something there, or may have. `status`: 0 without an answer."""
    return not undone(method, status) and not (400 <= status < 500 and status != 408)


@dataclass(slots=True)
class ServerClock:
    """Which of two edits is the newer: told by our clock. A service tells its own in the `Date` of its answers."""

    now: Callable[[], float]
    ahead: float = 0.0  # how far ours is ahead of theirs
    at: float = 0.0  # theirs, as the last answer had it

    def heard(self, date: str | None) -> None:
        try:
            there = parsedate_to_datetime(date or "").timestamp()
        except (ValueError, TypeError):
            there = 0.0
        if there and abs((ahead := round(self.now() - there)) - self.ahead) > 2:  # whole seconds, and it was on its way
            self.ahead = float(ahead)
        self.at = there or self.now() - self.ahead

    def ours(self, at: float) -> float:
        """A time of theirs by our clock. 0 stays 0: nobody knows."""
        return at + self.ahead if at else 0.0


class Denied(Exception):
    """The person must log in again."""


class Closed(Denied):
    """This one calendar is not there any more, or no longer open to the login: nothing can be in it for us."""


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
    updated: float = 0.0  # Unix seconds, by the service's clock: the last change of any part
    deleted: bool = False
    stamp: float = field(default=0.0, kw_only=True, compare=False)  # by its clock, and no change of ours. 0: not known
    series: Series | None = None
    raw: Any = None  # as the service gave it, for writing back what we do not understand
    half: bool = False  # the service did not let us put right what is left of it there: to be asked for again
    untouched: bool = False  # the service itself says that nothing was done to it since it was made
    born: str = ""  # which of our creates made it: another one each time, and the same in a copy that a person makes
    mark: str = ""  # which of our creates made it, when we chose that before we sent it (`Service.creates`)
    # Dates of which the service shows nothing: what `series` has of them is what we meant to write. Who
    # has read the event since we were cut off, and seen a person's change there, knows better
    unseen: tuple[str, ...] = ()
    # The parts (whose.PARTS) of which a date that somebody saves can keep a copy of what its series said until then.
    # What it shows of just that, nobody gave it (whose.follows)
    copies: Collection[str] = ()
    # (`raw` of the last reading, whether a write of ours may have arrived since): the dates that somebody saved since
    # then, and well after their series was changed. True: the service had nothing of this one in that reading, so what
    # it shows was given to it after that. None: the service cannot tell
    later: Callable[[Any, bool], Mapping[str, bool]] | None = field(default=None, compare=False)
    # `updated` of each part, where the service tells: "" is the series itself, the others are dates. 0: only ours.
    # The answer to a write may know it less well than the next reading
    times: Mapping[str, float] = field(default_factory=dict, compare=False)
    # (series, date or "" for the series itself, `raw` of the last reading): whether our last write of that part was
    # this one and has arrived since then. What is different now was said after it, whatever the clocks say. None: the
    # service cannot tell
    over: Callable[[Series, str, Any], bool] | None = field(default=None, compare=False)
    # The revision of the hub when this was asked for (sync.py sets it). None: not a reading of its own
    asked: int | None = field(default=None, compare=False)

    def at(self, unit: str = "") -> float:
        """When a part was changed there, at the latest. `unit`: as in sync.units."""
        return self.times.get(unit[2:] if unit.startswith("o:") else "", self.updated)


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
    `found`(id, dates, zone, when): a person had given these dates of the event something of their own, and a change of
    ours has just taken the dates from its series. Called before they go there. The dates' own values, as in `Series`.
    `recall`(id, series, dates): the series, where these dates are as we last saw them there, if we did after a change
    of ours was cut off. Asked before the rest of that change is done: what a person did there meanwhile is known.
    `asleep`(id, zone): what dates have here that the series of the event does not have now, for when it has them again
    there, on the clocks of that zone.
    `server_clock`: gets our clock as its `now`.
    `deletes`(): what was to be read before a delete has been, and the next request deletes the event.

    Set before `changes`:
    `doubted`: the events that we asked to be deleted without an answer, by id, as we knew them (`etag`).
    `still`(id): one of those is in a list, and nothing was done to it since. Called before the next request.
    `seen`(event): it has been read, and what was left to do of a change of ours is done. Called before the next
    request: the answer of `changes` may never come, when another event cannot be read."""

    # Set when a request that changes something was done, or may have been. Who calls `update` clears it before: a
    # change that was refused as a whole can then be told from what is found there later.
    acted: bool
    server_clock: ServerClock
    # What `update` has written for certain, also when it ends with an error: dates with their contents, and "" once the
    # series is written. Empty when `update` begins. Should one of these be as it was before, a person has put it back.
    arrived: dict[str, Any]
    # After `delete`: it was gone already. May be left out
    was_gone: bool
    # Whether an id is that of one event in all the calendars of the login. May be left out: no
    one_mailbox: bool
    # Whether an id in this calendar is that of the event with that id in another calendar of the login, moved by a
    # person. May be left out: then nobody can tell.
    same_id: Callable[[str, str], bool]
    # Set before `create`: what `extras` said of the event that was here in its place, or that it was split from. The
    # new one gets it too. None: nothing.
    extra: Any
    made: Callable[[str, str], None] | None
    used: Callable[[str], None] | None
    deletes: Callable[[], None] | None
    creates: Callable[[str, str], None] | None
    doubted: dict[str, Remote]
    still: Callable[[str], None] | None
    seen: Callable[[Remote], None] | None
    found: Callable[[str, dict[str, Any], str, float], None] | None
    asleep: Callable[[str, str], dict[str, dict[str, Any]]] | None
    recall: Callable[[str, Series, tuple[str, ...]], Series] | None

    def changes(self, token: str | None) -> Changes: ...

    def get(self, remote_id: str) -> Remote | None: ...

    def create(self, key: str, series: Series) -> Remote:
        """The same key again returns the event made the first time."""
        ...

    def update(self, remote: Remote, series: Series) -> Remote:
        """Raises Changed when remote.etag is no longer the event's."""
        ...

    def delete(self, remote: Remote) -> None:
        """Raises Changed like update; gone already is fine, and `was_gone` says so."""
        ...

    def extras(self, raw: Any) -> Any:
        """What `Remote.raw` has of an event that is no part of a Series: an alarm, a colour, whether one is busy. For
        JSON; None: nothing."""
        ...

    def fits(self, series: Series) -> str | None:
        """Why this service cannot hold it, in words for people; None: it can."""
        ...
