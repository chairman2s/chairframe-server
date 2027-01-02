"""Two-way sync (docs/family.md, Sync). The store is the hub: each linked calendar is merged with it, never with
another calendar.

For every event in every linked calendar there is a *link*: the event's key here, its id there, and two shadows, the
value each side had for each part of the event when they last agreed. A side whose value differs from its own shadow has
changed. (Two shadows, not one: a service may keep our text in its own way, and that is no change.) A service is never
written to before what we are about to write is saved (`intents`), so an answer that got lost, or a crash, is
recognised when the event is seen again.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
import logging
import random
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import recur
from .ical import OUR_UID
from .model import OVERRIDE_FIELDS, Changed, Closed, Denied, NotThere, Remote, Series, Service, ServiceDown
from .series import canon, canon_override, has_date, on_date, on_the_clock, outward, rule
from .whose import PARTS, cancelled_there, edits, follows, same_notes, same_time, shows

log = logging.getLogger(__name__)

# How often a calendar is asked for news, whatever the service: a random time in between, so homes do not all ask at
# once. For one kind of service, or a longer pause, change it here only (docs/family.md, "How often").
POLL_SECONDS = (54.0, 66.0)
OPENED_SECONDS = 60.0  # the settings page has been away this long: it is opened anew
LOOK_SECONDS = 1.0  # how soon an edit made here is on its way
BACKOFF = (30.0, 3600.0)
BACKOFF_ASKED = (300.0, 7200.0)  # the service itself asked us to wait: too many requests
STUCK_AFTER = 4  # tries for one event while others get through
STUCK_SECONDS = 6 * 3600.0
GONE = 5  # so many times in a row the service does not know a calendar: it was deleted there
LATE_SECONDS = 900  # so long a request that got no answer may still be carried out
_ORPHAN = "?"  # in sync_past, before a key: what we sent for it and had no answer to
_PAST = 400 * 86_400.0  # how long an event that was deleted there is known again
_TRIES = 8  # rounds of read, merge and write for one event in one step
_IN_A_ROW = 3  # events that fail one after the other: the service is away, not the event odd
GUARD_FROM = 20  # events; below this, deleting most of them is an ordinary day

Units = dict[str, Any]  # parts that merge as one: title, when, location, notes, rrule, and "o:<date>" for each override
SYNCED = {*OVERRIDE_FIELDS, "all_day", "cancelled"}  # of a single date; what else it has stays here: people, remind, …
_PENDING: Any = {"?": 1}  # a shadow no value is equal to: that side has yet to get the merged value
_KEY = re.compile(r"[A-Za-z0-9_@.:-]{1,120}")
_NAMED = re.compile(r"(\.\.c[0-9a-f]{6}(-\d+)?)?(\.\.\d)?$")  # what a name has after the key: _Run._name, _write
# What the adapters say of somebody else's invitation. What cannot be changed for another reason is not one.
_INVITED = (
    "Only the person who made this invitation can change it.",
    "Someone else invited you to this: only they can change it. Answer or decline it in Outlook",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_accounts (
  key TEXT PRIMARY KEY, service TEXT NOT NULL, login TEXT NOT NULL, calendar TEXT NOT NULL, name TEXT NOT NULL,
  person TEXT NOT NULL, mirror INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'new', problem TEXT NOT NULL DEFAULT '',
  synced_at REAL NOT NULL DEFAULT 0, token TEXT, hub_rev INTEGER NOT NULL DEFAULT 0, home TEXT NOT NULL DEFAULT '',
  tries INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0, answer TEXT NOT NULL DEFAULT '',
  made_at REAL NOT NULL, read_at REAL NOT NULL DEFAULT 0, closed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sync_links (
  account TEXT NOT NULL, key TEXT NOT NULL, state TEXT NOT NULL, remote_id TEXT NOT NULL DEFAULT '',
  etag TEXT NOT NULL DEFAULT '', old_etags TEXT NOT NULL DEFAULT '[]', uid TEXT NOT NULL DEFAULT '',
  updated REAL NOT NULL DEFAULT 0, sh TEXT NOT NULL DEFAULT '{}', sr TEXT NOT NULL DEFAULT '{}', raw TEXT,
  intents TEXT NOT NULL DEFAULT '[]', rewrites TEXT NOT NULL DEFAULT '{}', made INTEGER NOT NULL DEFAULT 0,
  pending INTEGER NOT NULL DEFAULT 0, why TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0,
  next_at REAL NOT NULL DEFAULT 0, linked_at REAL NOT NULL DEFAULT 0, listed INTEGER NOT NULL DEFAULT 0,
  reread INTEGER NOT NULL DEFAULT 0, born TEXT NOT NULL DEFAULT '',
  missed INTEGER NOT NULL DEFAULT 0, known INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
  deleting REAL NOT NULL DEFAULT 0, before TEXT NOT NULL DEFAULT '[]', lost REAL NOT NULL DEFAULT 0,
  moved REAL NOT NULL DEFAULT 0, passed REAL NOT NULL DEFAULT 0, half REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (account, key));
CREATE INDEX IF NOT EXISTS sync_links_remote ON sync_links (account, remote_id);
CREATE INDEX IF NOT EXISTS sync_links_uid ON sync_links (uid);
CREATE INDEX IF NOT EXISTS sync_links_key ON sync_links (key);
CREATE TABLE IF NOT EXISTS sync_past (
  account TEXT NOT NULL, remote_id TEXT NOT NULL, key TEXT NOT NULL, sr TEXT NOT NULL, at REAL NOT NULL,
  uid TEXT NOT NULL DEFAULT '', born TEXT NOT NULL DEFAULT '', missing INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (account, remote_id));
CREATE TABLE IF NOT EXISTS sync_creates (
  account TEXT NOT NULL, mark TEXT NOT NULL, key TEXT NOT NULL, sent TEXT NOT NULL, at REAL NOT NULL,
  remote_id TEXT NOT NULL, known INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (account, mark));
CREATE TABLE IF NOT EXISTS sync_extras ( -- what an event that is gone had there besides ours: Service.extras
  account TEXT NOT NULL, key TEXT NOT NULL, extras TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (account, key));
CREATE TABLE IF NOT EXISTS sync_sights ( -- versions seen there and not dealt with ('': seen that it is gone)
  account TEXT NOT NULL, remote_id TEXT NOT NULL, etag TEXT NOT NULL, asked INTEGER NOT NULL, -- `at`: the last time
  at REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (account, remote_id, etag));
"""


# -- merging -----------------------------------------------------------------------------------------------------------


def units(s: Series) -> Units:
    out: Units = {
        "title": s.title,
        "when": [s.start, s.end, s.tz, *([s.second] if s.second else [])],
        "location": s.location,
        "notes": s.notes,
        "rrule": s.rrule,
    }
    out.update({f"o:{d}": o for d, o in s.overrides.items()})
    return out


def from_units(u: Units) -> Series:
    start, end, tz, *second = u["when"]
    overrides = {n[2:]: o for n, o in u.items() if n.startswith("o:") and o is not None}
    return Series(
        u["title"], start, end, len(start) == 10, tz, u["location"], u["notes"], u["rrule"], overrides, *second
    )


def _on(u: Units, n: str) -> Any:
    """All of a single date, with what it has from its series."""
    own = u.get(n) or {}
    if own.get("cancelled") or not all(x in u for x in ("title", "when", "location", "notes")) or own == _PENDING:
        return own
    start, end = on_date(*u["when"][:2], n[2:])
    texts = [own.get(x, u[x]) for x in ("title", "location", "notes")]
    return [*texts, own.get("start", start), own.get("end", end), own.get("second") or [], u["when"][2]]


def _value(n: str, side: Series, now: Units, shadow: Units) -> Any:
    """What a side says about a part. A date its pattern no longer has is one it says nothing about."""
    v = now.get(n)
    old = shadow.get(n)
    if v is None and n.startswith("o:") and old not in (None, _PENDING) and not has_date(side, n[2:]):
        return old
    return v


def _names(*all_units: Units) -> list[str]:
    return sorted(set().union(*all_units))


def changed(side: Series, shadow: Units) -> bool:
    now = units(side)
    return any(
        _value(n, side, now, shadow) != shadow.get(n)
        and not (n == "rrule" and _same_dates(shadow.get(n), now.get(n), side))
        for n in _names(now, shadow)
    )


def _merge_date(
    h: Any, r: Any, base: Any, news: tuple[set[str], set[str]], newer: Callable[[str], bool], beneath: dict[str, Any]
) -> Any:
    """Both sides have changed the same date, differently. `news`: what a person changed on each side (whose.edits):
    what only looks changed beats nothing. An edit beats a cancellation, as it beats a delete. `beneath`: what people
    here gave the date before they cancelled it, that the other side had not heard of when it changed the date."""
    gone_h, gone_r = bool(h and h.get("cancelled")), bool(r and r.get("cancelled"))
    here, there = news
    if gone_h or gone_r:
        kept, other, edited = (h, r, there) if gone_h else (r, h, here)
        if (gone_h and gone_r) or not edited:
            return kept
        if not other:  # somebody has put it back to be as its series: the last one of the two
            return h if newer("cancelled") else r
        for part, fields in PARTS.items() if gone_h else ():
            if part not in there and any(f in beneath for f in fields):
                other = _without(other, fields) | {f: beneath[f] for f in fields if beneath.get(f) is not None}
        return other or None
    h, r, base = h or {}, r or {}, base if base and not base.get("cancelled") and base != _PENDING else {}
    out: dict[str, Any] = {}
    for part, fields in PARTS.items():
        a, b, was = ({f: x[f] for f in fields if f in x} for x in (h, r, base))
        if a == was:
            out.update(b)
        elif b == was or part not in there:
            out.update(a)
        else:
            out.update(b if part not in here or (a != b and not newer(part)) else a)
    return out or None


def _without(own: Mapping[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    return {f: v for f, v in own.items() if f not in fields}


_SERIES = ("title", "when", "location", "notes")  # what a date has from its series
_FIELDS_OF = {"when": ("start", "end", "second", "all_day", "tz")}


def merge(
    hub: Series,
    remote: Series,
    sh: Units,
    sr: Units,
    hub_time: Callable[[str, str], float],
    updated: Callable[[str], float],
    asleep: Units | None = None,
    said: Callable[[str], bool] = lambda unit: False,
    woken: Callable[[str], bool] = lambda unit: False,
    quiet: Callable[[str], bool] = lambda unit: False,
    beneath: Callable[[str], dict[str, Any]] = lambda unit: {},
    home: str = "UTC",
) -> Units:
    """The three-way merge. `hub_time(unit, field)`: when that was last changed here. `updated(unit)`: there, at the
    latest: some other part that it has one time with may have been the last. `asleep`: see _asleep.
    `said(unit)`: somebody here has changed that since both sides were the same, and may have put it back.
    `woken(unit)`: that side did not have what the date has here, as its series had left the date out, and nobody has
    said it since: no edit, for a cancel to lose to. `quiet(unit)`: nobody here has said anything of the date since both
    sides were the same. What was named for it before can show only now, as its series got something else, and then that
    is no edit for a cancel to lose to either. `beneath(unit)`: see _merge_date."""
    before, hub, remote = hub, _written_as(hub, sh, home), _written_as(remote, sr, home)
    respelt = hub != before  # that is all that somebody here did to its times, and no word against a move of it
    h, r = units(hub) | (asleep or {}), units(remote)

    def whole(n: str) -> Any:
        """Of a part of the series itself, what it is to be."""
        a, b = h.get(n), r.get(n)
        if a == b or b == sr.get(n):
            return a
        if a == sh.get(n) and not (not (respelt and n == "when") and said(n) and 0 < updated(n) < hub_time(n, "")):
            return b  # here nothing has changed, or it was put back, and they said something else after that
        return a if hub_time(n, "") > updated(n) else b

    z = ""
    if len({zone_of(u, home) for u in (h, r, sh, sr)} - {""}) > 1:
        z = zone_of({"when": whole("when")}, home)
        h, sh, r, sr = _in_one_zone(z, h, sh, r, sr, home)
    last = _agreed(sh, sr)
    out: Units = {}
    for n in _names(h, r, sh, sr):
        a, b = _value(n, hub, h, sh), _value(n, remote, r, sr)
        if n == "rrule" and a != b and (both := _of_both(whole("when"), (hub, h, last), (remote, r, sr))):
            out[n] = both
        elif n == "rrule" and a != b and _only_its_end(r, sr, remote) and h.get("when") != sh.get("when"):
            out[n] = a
        elif n == "rrule" and a != b and _only_its_end(h, sh, hub) and r.get("when") != sr.get("when"):
            out[n] = b
        elif a == b or b == sr.get(n):
            out[n] = a
        elif a == sh.get(n) and (_as_agreed(sh, sr, n) if n.startswith("o:") else whole(n) == b):
            out[n] = b
        elif n == "rrule" and _same_dates(sr.get(n), b, remote):
            out[n] = a
        elif n == "rrule" and _same_dates(sh.get(n), a, hub):
            out[n] = b
        elif n.startswith("o:"):
            day, was = n[2:], sr.get(n)
            here = edits(day, a, last.get(n), h, last, (z, z), home)
            there = edits(day, b, was, r, sr, (z, z), home)
            # A service may forget what its dates had when a person moves the series: no word against an edit of one
            if b is None and has_date(remote, day) and any(r.get(x) != sr.get(x) for x in ("when", "rrule")):
                there = set()
            if woken(n) or (b and b.get("cancelled") and quiet(n)):
                here = set()
            out[n] = _merge_date(a, b, was, (here, there), lambda f, n=n: hub_time(n, f) > updated(n), beneath(n))
        else:
            out[n] = whole(n)
    return out


def _agreed(sh: Units, sr: Units) -> Units:
    """What the hub had when the two last agreed. Where that was not told: what the other side has."""
    if "when" not in sh:
        return sr
    out = {n: sr.get(n) if u == _PENDING else u for n, u in sh.items()}
    return {n: u for n, u in out.items() if u is not None}


def _as_agreed(sh: Units, sr: Units, n: str) -> bool:
    """False: a date is still to get there what it has here, though nobody here has changed it; see _partly."""
    return n not in sh or n not in sr or sh[n] == sr[n] or _PENDING in (sh[n], sr[n])


def _in_one_zone(z: str, h: Units, sh: Units, r: Units, sr: Units, home: str) -> tuple[Units, Units, Units, Units]:
    """The times of single dates, all as the clock shows them in the zone that the merged series is to have. A side that
    gave its series another zone and left a date at its moment, or at its clock time, has said nothing about that date:
    it goes along with the zone when that side's zone is taken, and is as it was when it is not."""
    new = [dict(u) for u in (h, sh, r, sr)]
    for n in {n for u in new for n in u if n.startswith("o:")}:
        said = []
        for now, was in ((h, sh), (r, sr)):
            zone = zone_of(now, home)
            old = zone_of(was, home) or zone_of(sr, home) or zone  # was: pending, perhaps
            a, b = (None if u.get(n) == _PENDING else u.get(n) for u in (now, was))
            was_z = _to_zone(b, old, z)
            along = zone != old and bool(a and b) and _times(a) in (_times(b), _times(_to_zone(b, old, zone)))
            if not along or not a:
                said.append([_to_zone(a, zone, z), was_z, _times(a) != _times(b)])
            else:
                said.append([a if zone == z else {**_no_times(a), **_times(was_z)}, was_z, False])
        for one, other in (said, said[::-1]):
            if other[2] and one[0] and one[1] and not one[2]:  # an edit of the date itself is more than going along
                one[1] = {**_no_times(one[1]), **_times(one[0])}
        for u, v in zip(new, (said[0][0], said[0][1], said[1][0], said[1][1]), strict=True):
            if u.get(n) and u[n] != _PENDING:
                u[n] = v
    return new[0], new[1], new[2], new[3]


def zone_of(u: Units, home: str) -> str:
    """The clocks that the hours of its single dates are on. Empty: it says nothing of when it is."""
    when = u.get("when")
    return (when[2] or home) if isinstance(when, list | tuple) else ""


def _times(own: dict[str, Any] | None) -> dict[str, Any]:
    return {f: v for f, v in (own or {}).items() if f in ("start", "end", "second")}


def _no_times(own: dict[str, Any]) -> dict[str, Any]:
    return {f: v for f, v in own.items() if f not in ("start", "end", "second")}


def _to_zone(own: dict[str, Any] | None, old: str, new: str) -> dict[str, Any] | None:
    return recur.rezoned(own, old, new) if own else own


def _began(sent: Any, remote: Remote, home: str) -> Units:
    """What the two sides had when they parted. A list: one of these was sent, and which one arrived was never told."""
    if not isinstance(sent, list):
        return dict(sent)
    there = canon(remote.series, home) if remote.series else None
    r = json.loads(json.dumps(units(there))) if there else {}
    best = max(sent, key=lambda i: sum(r.get(n) == v for n, v in i.items()), default={})
    return {n: v for n, v in best.items() if n in r}


def _only_its_end(now: Units, was: Units, side: Series) -> bool:
    """A side that wrote the end of its series in another way, on the dates it had: "2 times" became "until 8 May". On
    the days the other side moved the series to, that is another end, which nobody asked for."""
    return now.get("when") == was.get("when") and _same_dates(was.get("rrule"), now.get("rrule"), side)


def _of_both(when: Any, *sides: tuple[Series, Units, Units]) -> str | None:
    """One side moved the series or gave it another rule, and the other one ended it on another day: both, when that is
    what happened. The end is a day, and the same one at the new time, whatever hour it was written with."""
    for (_, u, us), (ends, v, vs) in (sides, sides[::-1]):
        now, was, last, before = u.get("rrule"), us.get("rrule"), v.get("rrule"), vs.get("rrule")
        if not (now and was and last and before and us.get("when") and vs.get("when")):
            continue
        if [*v["when"]] != [*vs["when"]] or [*when] != [*u["when"]]:
            continue
        if recur.pattern(last) != recur.pattern(before) or _same_dates(before, last, ends):
            continue
        n = (date.fromisoformat(when[0][:10]) - date.fromisoformat(us["when"][0][:10])).days
        if _end_of(now) not in (_end_of(was), _end_of(was, n)):  # the store takes the end along with a move
            continue
        along = n if _same_moment([*vs["when"]], [*when]) else 0  # the last date is on another day in that zone
        return rule(recur.written(now, **_end_of(last, along)), when[0], when[2])
    return None


def _end_of(rrule: str, days: int = 0) -> dict[str, str | None]:
    p = recur.parse(rrule)
    if not p.until:
        return {"UNTIL": None, "COUNT": str(p.count) if p.count else None}
    last = date.fromisoformat(p.until[:8]) + timedelta(days=days)
    return {"UNTIL": f"{last:%Y%m%d}", "COUNT": None}


def _same_moment(a: list[Any], b: list[Any]) -> bool:
    """Of two `when`s: the series begins at the same time in another zone."""
    if not (a[2] and b[2] and len(a[0]) == len(b[0]) > 10):
        return False
    x, y = (datetime.fromisoformat(w[0]).replace(tzinfo=ZoneInfo(w[2])) for w in (a, b))
    return x.astimezone(UTC) == y.astimezone(UTC)


def _same_dates(was: Any, now: Any, side: Series) -> bool:
    """Whether only the day it ends was changed, and no date came or went with that: nothing to beat a real change of
    the other side with."""
    if not (isinstance(was, str) and was and isinstance(now, str) and now):
        return False
    if recur.pattern(was) != recur.pattern(now):
        return False
    a, b = sorted((recur.rule(x, side.start, side.tz) for x in (was, now)), key=lambda r: r.last)
    return a.last == b.last or b.next(a.last + timedelta(days=1)) is None


def _same_zone(a: Any, b: Any) -> bool:
    """The same times in zones with the same clocks: a service that has a coarser list of zones (Outlook)."""
    if not (isinstance(a, list) and isinstance(b, list)) or [a[:2], a[3:]] != [b[:2], b[3:]] or not a[2] or not b[2]:
        return False
    at = datetime.fromisoformat(a[0])
    x, y = ZoneInfo(a[2]), ZoneInfo(b[2])
    days = (at + timedelta(days=13 * i) for i in range(60))
    return all(d.replace(tzinfo=x).utcoffset() == d.replace(tzinfo=y).utcoffset() for d in days)


# -- records -----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Account:
    """One linked calendar."""

    key: str
    service: str  # "apple", "caldav", "google", "outlook"
    login: str  # which stored secret opens it
    calendar: str  # the service's name for the calendar
    name: str
    person: str = ""
    mirror: bool = True
    state: str = "new"  # new, ok, away, login, check
    problem: str = ""
    synced_at: float = 0.0
    token: str | None = None
    hub_rev: int = 0
    home: str = ""
    tries: int = 0
    next_at: float = 0.0
    answer: str = ""
    made_at: float = 0.0
    read_at: float = 0.0  # when we asked for what we have last dealt with all of
    closed: int = 0  # how many times in a row the service has said that it has no such calendar; GONE: for certain


@dataclass(slots=True)
class _Link:
    account: str
    key: str
    state: str = "new"  # new: to be made there; live; gone: deleted there; aside: there, and we cannot take it
    remote_id: str = ""
    etag: str = ""
    old_etags: list[str] = field(default_factory=list)
    uid: str = ""
    updated: float = 0.0
    sh: Units = field(default_factory=dict)  # what the hub had when they agreed
    sr: Units = field(default_factory=dict)  # what the service had
    raw: Any = None
    intents: list[Units] = field(default_factory=list)  # sent, and not known to have arrived
    rewrites: dict[str, Any] = field(default_factory=dict)  # part → [what we sent, what the service made of it]
    made: bool = False  # we made it there
    pending: bool = False  # the hub has something the service has not got
    why: str = ""  # it cannot be held there
    tries: int = 0
    next_at: float = 0.0
    linked_at: float = 0.0
    listed: bool = False  # the token we hold is from after it was made
    reread: bool = False  # set aside: something it said there is not in here yet
    half: float = 0.0  # when to ask for it again: what a change left behind there is not put right (Remote.half)
    born: str = ""  # Remote.born, or Remote.mark
    missed: bool = False  # it was gone there before we ever read it: if it is there again, someone has put it back
    known: int = 0  # the revision of the hub that they agree on: what people there have seen
    sent: int = 0  # that of what was sent last
    deleting: float = 0.0  # when we last asked for it to be deleted
    before: list[Units] = field(default_factory=list)  # what the series itself said there since the two last agreed
    lost: float = 0.0  # when we first saw it missing there, as long as another calendar may have it
    moved: float = 0.0  # a person moved it here from another calendar: its Remote.stamp then, or 1
    passed: float = 0.0  # when another calendar told of this one that it was there and is deleted, see _passed_through

    def remote(self) -> Remote:
        series = from_units(self.sr) if self.sr else None
        return Remote(self.remote_id, self.etag, None, self.uid, self.updated, False, series, self.raw)


_JSON = ("old_etags", "sh", "sr", "raw", "intents", "rewrites", "before")
_LINK = tuple(_Link.__dataclass_fields__)
_ACCOUNT = tuple(Account.__dataclass_fields__)


@dataclass(slots=True)
class _Plan:
    kind: str  # create, update, delete
    remote: Remote | None
    series: Series | None
    asked: bool = False  # for a delete: one before got no answer; for a change: the same one before
    missing: bool = False  # for a delete: it was gone there already, by no request of ours


@dataclass(slots=True)
class Report:
    """What one step did."""

    state: str = "ok"
    reads: int = 0
    writes: int = 0  # asked of the service
    hub: int = 0  # edits made here
    failed: int = 0
    kept: int = 0  # deleted here, and in again: it may have been put back there, and nobody can know
    waits: int = 0  # known, and left for a later step, as when another calendar has to be read first

    @property
    def quiet(self) -> bool:
        return self.state == "ok" and not (self.writes or self.hub or self.failed or self.waits)


class _Unseen:
    """The service has not said anything new about this event."""


UNSEEN = _Unseen()


class _Stop(Exception):
    """The service is away: go no further now."""

    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


# -- the sync ----------------------------------------------------------------------------------------------------------


class Syncer:
    """`services`: for each kind of service, what makes a Service for an account. `step` does one whole round for one
    account and is all there is to it; `start` calls it now and then from threads."""

    def __init__(
        self,
        store: Any,
        data_dir: Path,
        services: Mapping[str, Callable[[Account], Service]] | None = None,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
    ) -> None:
        self.store = store
        self.rng = rng or random.Random()
        self._opened = 0.0
        self.data_dir = Path(data_dir)
        self.services: dict[str, Callable[[Account], Service]] = dict(services or {})
        self.clock = clock
        self._made: dict[str, Service] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._mutex = threading.Lock()
        self._bell = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._listening = False
        self._removed: set[str] = set()
        self._busy: dict[str, threading.Thread] = {}
        self._declined: dict[str, str] = {}
        with self._tx() as db:
            for statement in _SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if "said" not in {row[1] for row in db.execute("PRAGMA table_info(sync_accounts)")}:  # from before it
                db.execute("ALTER TABLE sync_accounts ADD COLUMN said TEXT NOT NULL DEFAULT '{}'")
            if "reread" not in {row[1] for row in db.execute("PRAGMA table_info(sync_links)")}:  # from before it
                db.execute("ALTER TABLE sync_links ADD COLUMN reread INTEGER NOT NULL DEFAULT 0")
            if "born" not in {row[1] for row in db.execute("PRAGMA table_info(sync_links)")}:
                db.execute("ALTER TABLE sync_links ADD COLUMN born TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE sync_links ADD COLUMN missed INTEGER NOT NULL DEFAULT 0")
                db.execute(  # Google's ids say it themselves
                    "UPDATE sync_links SET born=remote_id WHERE made"
                    " AND account IN (SELECT key FROM sync_accounts WHERE service='google')"
                )
            if "known" not in {row[1] for row in db.execute("PRAGMA table_info(sync_links)")}:
                db.execute("ALTER TABLE sync_links ADD COLUMN known INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE sync_links ADD COLUMN sent INTEGER NOT NULL DEFAULT 0")
                db.execute(
                    "UPDATE sync_links SET known=COALESCE"
                    "((SELECT hub_rev FROM sync_accounts a WHERE a.key=sync_links.account), 0)"
                )
                db.execute("UPDATE sync_links SET sent=known")
            if "deleting" not in {row[1] for row in db.execute("PRAGMA table_info(sync_links)")}:
                db.execute("ALTER TABLE sync_links ADD COLUMN deleting REAL NOT NULL DEFAULT 0")
            if "before" not in {row[1] for row in db.execute("PRAGMA table_info(sync_links)")}:
                db.execute("ALTER TABLE sync_links ADD COLUMN before TEXT NOT NULL DEFAULT '[]'")
            if "lost" not in {row[1] for row in db.execute("PRAGMA table_info(sync_links)")}:
                db.execute("ALTER TABLE sync_links ADD COLUMN lost REAL NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE sync_links ADD COLUMN moved REAL NOT NULL DEFAULT 0")
            if "passed" not in {row[1] for row in db.execute("PRAGMA table_info(sync_links)")}:
                db.execute("ALTER TABLE sync_links ADD COLUMN passed REAL NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE sync_links ADD COLUMN half REAL NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE sync_accounts ADD COLUMN closed INTEGER NOT NULL DEFAULT 0")
            if "uid" not in {row[1] for row in db.execute("PRAGMA table_info(sync_past)")}:
                db.execute("ALTER TABLE sync_past ADD COLUMN uid TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE sync_past ADD COLUMN born TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE sync_past ADD COLUMN missing INTEGER NOT NULL DEFAULT 0")
            db.execute("CREATE INDEX IF NOT EXISTS sync_past_uid ON sync_past (uid)")
            if "read_at" not in {row[1] for row in db.execute("PRAGMA table_info(sync_accounts)")}:
                db.execute("ALTER TABLE sync_accounts ADD COLUMN read_at REAL NOT NULL DEFAULT 0")
            if "at" not in {row[1] for row in db.execute("PRAGMA table_info(sync_sights)")}:
                db.execute("ALTER TABLE sync_sights ADD COLUMN at REAL NOT NULL DEFAULT 0")

    # the store

    def _tx(self) -> Any:
        """The store's own transaction, so that an edit here and the shadow of it are saved together or not at all."""
        return self.store.transaction()

    def home(self) -> str:
        return self.store.settings()["tz"]

    # accounts

    def _account(self, db: sqlite3.Connection, key: str) -> Account | None:
        row = db.execute(f"SELECT {','.join(_ACCOUNT)} FROM sync_accounts WHERE key=?", (key,)).fetchone()
        if row is None:
            return None
        a = Account(*row)
        a.mirror = bool(a.mirror)
        return a

    def linked(self) -> list[Account]:
        with self._tx() as db:
            keys = [r[0] for r in db.execute("SELECT key FROM sync_accounts ORDER BY rowid").fetchall()]
            return [a for k in keys if (a := self._account(db, k))]

    def _set_account(self, key: str, **values: Any) -> None:
        names = ",".join(f"{k}=?" for k in values)
        with self._tx() as db:
            db.execute(f"UPDATE sync_accounts SET {names} WHERE key=?", (*values.values(), key))

    def _say(
        self, key: str, state: str, code: str, problem: str, args: dict[str, Any] | None = None, **values: Any
    ) -> None:
        """The state, and what is wrong: in words, and as a code for pages in another language."""
        said = json.dumps({"problem": problem, "code": code, "args": args or {}}, ensure_ascii=False)
        self._set_account(key, state=state, problem=problem, said=said, **values)

    def account(self, key: str) -> Account | None:
        with self._tx() as db:
            return self._account(db, key)

    def accounts(self) -> list[dict[str, Any]]:
        """For the pages. Nothing secret."""
        with self._tx() as db:
            said = {k: json.loads(v) for k, v in db.execute("SELECT key, said FROM sync_accounts").fetchall()}
            counts = {
                r[0]: r[1:]
                for r in db.execute(
                    "SELECT account, SUM(state='live'), SUM(why!='') FROM sync_links GROUP BY account"
                ).fetchall()
            }
        return [
            {
                "key": a.key,
                "service": a.service,
                "name": a.name,
                "person": a.person,
                "mirror": a.mirror,
                "state": a.state,
                "synced_at": a.synced_at,
                "problem": a.problem,
                **_code(a, said.get(a.key) or {}),
                "events": (counts.get(a.key) or (0, 0))[0],
                "wall_only": (counts.get(a.key) or (0, 0))[1],
            }
            for a in self.linked()
        ]

    def invited(self) -> dict[str, str]:
        """Somebody else's invitations, which only the service can answer: event -> kind of service. One deleted here
        stays one: if it is put back, it is here some seconds before it is linked again."""
        marks = ",".join("?" * len(_INVITED))
        with self._tx() as db:
            found = db.execute(
                "SELECT l.key, a.service FROM sync_links l JOIN sync_accounts a ON a.key=l.account WHERE l.state='live'"
                f" AND json_extract(l.raw, '$.read_only') IN ({marks}) ORDER BY a.rowid DESC",
                _INVITED,
            ).fetchall()
            out = {key: service for key, service in found}
            gone = {r[0] for r in db.execute("SELECT key FROM sync_links WHERE state='gone'")} if self._declined else ()
            self._declined = {k: s for k, s in self._declined.items() if k in gone}
            self._declined |= {k: s for k, s in out.items() if self.store.get("events", k) is None}
            return self._declined | out

    def add_account(
        self, service: str, calendar: str, name: str, *, login: str = "", person: str = "", mirror: bool = True
    ) -> str:
        """Links a calendar. The same calendar again is the same account, with its settings changed."""
        with self._tx() as db:
            row = db.execute(
                "SELECT key FROM sync_accounts WHERE service=? AND login=? AND calendar=?", (service, login, calendar)
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE sync_accounts SET name=?, person=?, mirror=?, hub_rev=0, next_at=0 WHERE key=?",
                    (name, person, int(mirror), row[0]),
                )
                return str(row[0])
            key = "a" + secrets.token_hex(6)
            db.execute(
                "INSERT INTO sync_accounts (key, service, login, calendar, name, person, mirror, made_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (key, service, login, calendar, name, person, int(mirror), self.clock()),
            )
        self._bell.set()
        return key

    def remove_account(self, key: str) -> None:
        """Forgets the calendar. Its events stay, here and there."""
        self._removed.add(key)  # a step that is under way ends after the event it is at
        with self._lock(key), self._tx() as db:
            db.execute("DELETE FROM sync_links WHERE account=?", (key,))
            db.execute("DELETE FROM sync_past WHERE account=?", (key,))
            db.execute("DELETE FROM sync_creates WHERE account=?", (key,))
            db.execute("DELETE FROM sync_extras WHERE account=?", (key,))
            db.execute("DELETE FROM sync_sights WHERE account=?", (key,))
            db.execute("DELETE FROM sync_accounts WHERE key=?", (key,))
        self.forget_service(key)

    def answer(self, key: str, answer: str) -> None:
        """To "check": "accept" lets the deletions through once, "restore" puts the events back."""
        if answer not in ("accept", "restore"):
            raise ValueError(answer)
        self._set_account(key, answer=answer, next_at=0)
        self._bell.set()

    def forget_service(self, key: str) -> None:
        """After a new login: the next step makes the service again."""
        self._made.pop(key, None)  # not closed: a step may be using it

    def logged_in(self, login: str) -> None:
        for a in self.linked():
            if a.login == login:
                self.forget_service(a.key)
                self._set_account(a.key, state="new", problem="", tries=0, next_at=0)
        self._bell.set()

    def _service(self, a: Account) -> Service:
        if a.key not in self._made:
            if a.service not in self.services:
                raise Denied("This server does not know how to open this calendar.")
            self._made[a.key] = self.services[a.service](a)
        return self._made[a.key]

    def _lock(self, key: str) -> threading.Lock:
        with self._mutex:
            return self._locks.setdefault(key, threading.Lock())

    # links

    def _link(self, db: sqlite3.Connection, where: str, *args: Any) -> _Link | None:
        row = db.execute(f"SELECT {','.join(_LINK)} FROM sync_links WHERE {where}", args).fetchone()
        if row is None:
            return None
        values = dict(zip(_LINK, row, strict=True))
        for f in _JSON:
            values[f] = json.loads(values[f]) if values[f] is not None else None
        for f in ("made", "pending", "listed", "reread"):
            values[f] = bool(values[f])
        return _Link(**values)

    def _save(self, db: sqlite3.Connection, link: _Link) -> None:
        values = []
        for f in _LINK:
            v = getattr(link, f)
            values.append(json.dumps(v, ensure_ascii=False) if f in _JSON and v is not None else v)
        marks = ",".join("?" * len(_LINK))
        db.execute(f"INSERT OR REPLACE INTO sync_links ({','.join(_LINK)}) VALUES ({marks})", values)

    # one round

    def step(self, account: str) -> Report:
        """Reads what changed there, merges it with what changed here, and writes both ways. Raises nothing a service
        can cause: what went wrong is in the account's state."""
        with self._lock(account):
            with self._tx() as db:
                a = self._account(db, account)
            if a is None or (a.state == "check" and not a.answer):
                return Report(a.state if a else "gone")
            if a.home and a.home != self.home():
                self.forget_service(a.key)  # it may have been told the zone when it was made
            report = Report()
            try:
                _Run(self, a, self._service(a), report).go()
            except _Leave:
                report.state = "gone"
            except _Check as e:
                report.state = "check"
                self._say(a.key, "check", e.code, str(e), e.about, answer="")
            except Denied as e:
                report.state = "login"
                self._say(
                    a.key, "login", "login", str(e) or "Log in again.", closed=GONE if isinstance(e, Closed) else 0
                )
            except (ServiceDown, _Stop) as e:
                report.state = "away"
                self._set_account(a.key, closed=a.closed + 1 if isinstance(e, NotThere) else 0)
                self._away(a, str(e), getattr(e, "retry_after", None))
            except Exception as e:  # a fault here must not stop the other calendars, nor spin
                log.exception("family sync: a step failed")
                report.state = "away"
                self._away(a, f"Something went wrong here ({type(e).__name__}).", None, "fault")
            return report

    def _away(self, a: Account, why: str, retry_after: float | None, code: str = "away") -> None:
        first, most = BACKOFF if retry_after is None else BACKOFF_ASKED
        wait = min(most, first * 2 ** min(a.tries, 12)) * self.rng.uniform(0.5, 1.0)
        if retry_after:  # never before that, and not all homes in the same second after it
            wait = max(wait, retry_after * self.rng.uniform(1.0, 1.25))
        problem = (why or "The calendar did not answer.") + " Trying again by itself."
        self._say(a.key, "away", code, problem, tries=a.tries + 1, next_at=self.clock() + wait)

    def _next_poll(self) -> float:
        now = self.clock()
        at = now + self.rng.uniform(*POLL_SECONDS)
        for _ in range(20):
            if 2 <= at % 60 <= 58:  # the whole minute is when everybody else's timers go off
                break
            at = now + self.rng.uniform(*POLL_SECONDS)
        return at

    # by itself

    def start(self) -> None:
        if self._thread is None:
            if not self._listening:
                self.store.listen(self._bell.set)
                self._listening = True
            self._stopping.clear()
            self._thread = threading.Thread(target=self._loop, name="family-sync", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        self._bell.set()
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None
        for t in list(self._busy.values()):
            t.join(timeout=10)

    def wake(self, account: str | None = None) -> None:
        """Something changed here, or (with an account) a person wants it now, whatever it is waiting for."""
        if account and (a := self.account(account)):
            self._set_account(account, next_at=0, state="new" if a.state == "login" else a.state)
        self._bell.set()

    def opened(self) -> None:
        """Someone looks at the linked calendars: ask for news now. Not again while the page stays open."""
        last, self._opened = self._opened, self.clock()
        if abs(self._opened - last) < OPENED_SECONDS:
            return
        for a in self.linked():
            if a.state == "ok":  # one that is away waits as long as it was asked to
                self._set_account(a.key, next_at=0)
        self._bell.set()

    def _loop(self) -> None:
        looked = -1
        while not self._stopping.is_set():
            self._bell.wait(LOOK_SECONDS)
            self._bell.clear()
            if self._stopping.is_set():
                return
            try:
                rev, now = self.store.rev, self.clock()
                edited, looked = rev != looked, rev
                for a in self.linked():
                    t = self._busy.get(a.key)
                    if t and t.is_alive():
                        looked = -1  # it may have looked before the edit
                        continue
                    due = now >= a.next_at or a.next_at > now + 2 * BACKOFF_ASKED[1] + 86400  # the clock was set back
                    if a.state == "ok" and edited and not due:
                        news = self.store.changes_since(a.hub_rev)
                        due = any(coll in ("events", "overrides", "settings") for coll, _ in news)
                    if a.state in ("login", "check") and not a.answer:
                        due = False
                    if due:
                        self._busy[a.key] = t = threading.Thread(
                            target=self._step_logged, args=(a.key,), name=f"family-sync-{a.service}", daemon=True
                        )
                        t.start()
            except Exception:
                log.exception("family sync: the round failed")

    def _step_logged(self, key: str) -> None:
        try:
            self.step(key)
        except Exception:  # the store itself: closed, or the disk is full
            log.exception("family sync: a step failed")


class _Odd(Exception):
    """The store cannot hold what the service has."""


@dataclass(slots=True)
class _Hub:
    """An event as it is here."""

    record: dict[str, Any]
    dates: dict[str, dict[str, Any]]  # its single-date changes, dormant ones too
    series: Series  # canonical


def _asleep(hub: _Hub, there: Series, home: str) -> Units:
    """What dates have here that the series does not have now, and has there: that is as true as before, though a page
    does not show it."""
    out: Units = {}
    if there.rrule:
        for d, record in hub.dates.items():
            if has_date(there, d) and not has_date(hub.series, d):
                out[f"o:{d}"] = canon_override(hub.series, d, record, home)
    return {n: own for n, own in out.items() if own}


def _made_key(what: str) -> str:
    """The same key each time the same event comes in, so that coming in twice makes one."""
    return "x" + hashlib.sha256(what.encode()).hexdigest()[:24]


def _written_as(s: Series, like: Units, home: str) -> Series:
    """The same event with its time written as in `like`, if that is the same time (whose.same_time), else as it is. So
    who only gives an event another name of its zone has said nothing, here or in any calendar: each keeps it as it was
    written there."""
    if "when" not in like or not same_time(units(s), like, home):
        return s
    start, end, tz, *second = like["when"]
    return replace(s, start=start, end=end, tz=tz, second=list(second[0]) if second else [])


def _as_known(there: Series, sr: Units) -> Series:
    """The second of two times has no other form than UTC in some calendars, and a program that rewrites the event may
    leave out which zone it has. The same moments in UTC are no news.
    Nor is it what the clocks make of a start or end that they skip on the first date, where no other date shows it."""
    when = sr.get("when")
    news = isinstance(when, list) and [there.start, there.end] != when[:2]
    if there.rrule and news and when[2] == there.tz and len(when[0]) > 10 and len(there.start) > 10:
        first = date.fromisoformat(there.start[:10])
        others = recur.dates(there, first + timedelta(days=1), first + timedelta(days=800))
        own = (there.overrides.get(d.isoformat()) or {} for d in others)
        start, end = on_the_clock(when[0], when[1], there.tz)[:2]
        ends = (end, max(start, on_the_clock(when[1], when[1], there.tz)[0]))  # as long as it was, or each by itself
        if there.start == start and there.end in ends and all(o.get("cancelled") or "start" in o for o in own):
            return replace(there, start=when[0], end=when[1], second=list(when[3]) if len(when) > 3 else [])
    if there.tz != "UTC" or there.rrule or not isinstance(when, list) or len(when) < 4 or when[2] == "UTC":
        return there
    same = on_the_clock(there.start, there.end, "UTC") == on_the_clock(*(_utc(*when)), "UTC")
    return replace(there, start=when[0], end=when[1], tz=when[2], second=list(when[3])) if same else there


def _as_seen(there: Series, unseen: Iterable[str], link: _Link, home: str) -> Series:
    """With what a person had done there to dates that the service has nothing of now, as we have read it before."""
    own, zone = dict(there.overrides), there.tz or home
    for d in unseen if link.sr else ():
        was, *sent = (_to_zone(u.get(f"o:{d}"), zone_of(u, home), zone) for u in (link.sr, *link.intents))
        if own.get(d) not in sent:
            own[d] = was
    return replace(there, overrides={d: o for d, o in own.items() if o})


def _as_meant(there: Series, remote: Remote, link: _Link, home: str) -> Series:
    """Without what its dates only show because their series said so before (whose.follows). One that was saved later
    has been given that when the service had nothing of it before, or when nothing else of it is new: why else was it
    saved?"""
    now = units(there)
    once = [u for u in (link.sr, *link.before, *link.intents) if "when" in u]
    dates, zone = dict(there.overrides), there.tz or home
    later = remote.later(link.raw, bool(link.intents)) if remote.later else {}
    for d in there.overrides if link.sr else ():
        own, had, here = dates[d], link.sr.get(f"o:{d}") or {}, link.sh.get(f"o:{d}", {})
        if link.pending and here != _PENDING:  # what it had there alone was still to go with the series
            had = {f: v for f, v in had.items() if f in (here or {})}

        # What we have asked for is not left over: somebody here named for the date what its series said
        meant = _to_zone(link.intents[-1].get(f"o:{d}"), zone_of(link.intents[-1], home), zone) if link.intents else {}

        def old(part: str, own: dict[str, Any] = own, d: str = d, meant: dict[str, Any] = meant or {}) -> bool:
            if part not in own or part not in remote.copies or meant.get(part) == own[part]:
                return False
            if part == "start":
                return any(shows(d, own, now["when"], u["when"], home) for u in once)
            alike = same_notes if part == "notes" else str.__eq__
            return any(alike(own[part], u.get(part) or "") for u in once)

        if not own.get("cancelled") and not had.get("cancelled") and (gone := follows(had, old)):
            rest = _without(own, {f for part in gone for f in PARTS[part]})
            if d not in later or (not later[d] and any(had.get(f) != v for f, v in rest.items())):
                dates[d] = rest
    return replace(there, overrides={d: own for d, own in dates.items() if own})


def _went_on(link: _Link, was: Units) -> None:
    """`link.sr` was this, and has more of our change now, while its dates are still to follow (_as_meant)."""
    old = {n: was[n] for n in _SERIES if n in was}
    if any(link.sr.get(n) != v for n, v in old.items()) and old not in link.before:
        link.before = [*link.before, old][-6:]


def _utc(start: str, end: str, tz: str, second: list[str]) -> tuple[str, str]:
    a, b = recur.moments(datetime.fromisoformat(start), datetime.fromisoformat(end), tz, second)
    return recur.show(a.replace(tzinfo=None), False), recur.show(b.replace(tzinfo=None), False)


def _spoken(own: dict[str, Any]) -> dict[str, Any]:
    """A single-date change as an edit in the store."""
    if own.get("cancelled"):
        return {"cancelled": True}
    return own | ({"all_day": len(own["start"]) == 10} if "start" in own else {})


def _read_only(remote: Remote) -> bool:
    return isinstance(remote.raw, dict) and bool(remote.raw.get("read_only"))


def _must(s: Series | None) -> Series:
    if s is None:
        raise _Odd("it has no time")
    return s


class _Leave(Exception):
    """The server is stopping, or the calendar was unlinked."""


class _Check(Exception):
    """People must say whether this many deletions are meant."""

    def __init__(self, message: str, code: str, args: dict[str, Any]) -> None:
        super().__init__(message)
        self.code, self.about = code, args


def _code(a: Account, said: dict[str, Any]) -> dict[str, Any]:
    """The code of an account's problem. One that another part of the server wrote has the code of its state."""
    if a.problem and said.get("problem") == a.problem:
        return {"code": said["code"], "code_args": said["args"]}
    return {"code": a.state if a.problem else "", "code_args": {}}


_SIGHTS = "SELECT remote_id, etag, asked FROM sync_sights WHERE account=?"
_SIGHT = (  # the revision of the first time that this version was seen, and the time of the last
    "INSERT INTO sync_sights (account, remote_id, etag, asked, at) VALUES (?,?,?,?,?)"
    " ON CONFLICT DO UPDATE SET at=excluded.at"
)
_PASS = (ServiceDown, Denied, _Leave, _Stop, _Check, sqlite3.Error)  # not about one event


class _Run:
    """One step for one account."""

    def __init__(self, syncer: Syncer, a: Account, service: Service, report: Report) -> None:
        self.s, self.a, self.service, self.report = syncer, a, service, report
        self.home = syncer.home()
        self.in_a_row = 0
        self.dropped: set[str] = set()  # copies of ours taken away in this round: the list still has them
        self.again = False  # something was left lying: read the same news once more next time
        self.read_at = a.read_at  # when we last asked for the news, and came to all of it
        self.young: set[str] = set()  # ids of what was made in this step: after the list was, though the id was in it
        self.absent: dict[str, int] = {}  # id → the revision of the hub when we asked, and first heard that it is gone

    def go(self) -> None:
        s, a = self.s, self.a
        with s._tx() as db:
            rev = s.store.rev
            keys = self._changed_here(a.hub_rev if a.home == self.home else 0)
            db.execute(  # what was put back here while a delete of ours had no answer: that will not come any more
                "UPDATE sync_links SET intents='[]', next_at=0 WHERE account=? AND state='live' AND NOT pending"
                " AND intents='[{}]' AND next_at>0 AND (next_at<=? OR next_at>?)",
                (a.key, s.clock(), s.clock() + LATE_SECONDS),
            )
            deleting = db.execute(
                "SELECT key FROM sync_links WHERE account=? AND state='live' AND etag!='' AND instr(intents, '{}')",
                (a.key,),
            ).fetchall()
            links = [s._link(db, "account=? AND key=?", a.key, key) for (key,) in deleting]
        self.service.doubted = {k.remote_id: Remote(k.remote_id, k.etag, k.key) for k in links if k}
        self.service.still = lambda remote_id: self._still(remote_id, rev)
        self.service.seen = lambda remote: self._seen(remote, rev)
        self.service.found = self._found
        self.service.asleep = self._sleeping
        self.service.server_clock.now = self.s.clock
        self.service.recall = self._recall
        self.read_at = s.clock()
        try:
            changes = self.service.changes(a.token)
        finally:
            self.service.doubted, self.service.still, self.service.seen = {}, None, None
        self.report.reads += 1
        with s._tx() as db:
            sights = {(i, etag): n for i, etag, n in db.execute(_SIGHTS, (a.key,)).fetchall()}
        items = {r.remote_id: replace(r, asked=rev) for r in changes.items}
        for i, r in items.items():
            if r.etag:
                r.asked = sights.get((i, r.etag), rev)
        gone = {i for i, r in items.items() if r.deleted}
        with s._tx() as db:
            live = dict(
                db.execute(
                    "SELECT remote_id, key FROM sync_links WHERE account=? AND state='live'", (a.key,)
                ).fetchall()
            )
            unlisted = [
                r[0]
                for r in db.execute(
                    "SELECT remote_id FROM sync_links WHERE account=? AND state='live' AND NOT listed", (a.key,)
                ).fetchall()
            ]
        if changes.full:
            gone |= set(live) - set(items)
        with s._tx() as db:
            # Deleted there, and none of ours had an answer yet: one of them was there. If it comes back, it is put back
            db.executemany(
                "UPDATE sync_creates AS c SET known=1 WHERE account=? AND remote_id=? AND NOT EXISTS"
                " (SELECT 1 FROM sync_creates o WHERE o.account=c.account AND o.key=c.key AND o.known)",
                [(a.key, i) for i in gone],
            )
        gone &= set(live)
        self.absent = {i: sights.get((i, ""), rev) for i in gone}
        with s._tx() as db:
            # Should we not come to all of it, by a fault or because one has to wait for another, this is what was there
            # and when we asked. The same version later on is no news of what somebody did in between.
            # And one that we asked to be deleted, without an answer, was still there if it has the version it had then.
            known = {
                i: etag
                for i, etag, intents in db.execute(
                    "SELECT remote_id, etag, intents FROM sync_links WHERE account=? AND state='live'", (a.key,)
                ).fetchall()
                if {} not in json.loads(intents)
            }
            news = [
                (i, r.etag, r.asked) for i, r in items.items() if not r.deleted and r.etag and r.etag != known.get(i)
            ]
            db.executemany(
                "DELETE FROM sync_sights WHERE account=? AND remote_id=? AND (etag='')=?",
                [*((a.key, i, True) for i, *_ in news), *((a.key, i, False) for i in self.absent)],
            )
            db.executemany(
                _SIGHT, [(a.key, *x, s.clock()) for x in (*news, *((i, "", n) for i, n in self.absent.items()))]
            )
            db.executemany(
                "UPDATE sync_links SET missed=1 WHERE account=? AND remote_id=? AND state='live' AND etag=''",
                [(a.key, i) for i in gone],
            )
        self._passed_through(items, live)
        self._guard(live, gone, items, keys)

        with s._tx() as db:
            pending = [
                r[0]
                for r in db.execute(
                    "SELECT key FROM sync_links WHERE account=? AND pending AND next_at<=? ORDER BY tries",
                    (a.key, s.clock()),
                ).fetchall()
            ]
            aside = db.execute(
                "SELECT key, remote_id, (reread AND next_at<=?) OR (half AND half<=?) FROM sync_links"
                " WHERE account=? AND (reread OR half) AND remote_id!=''",
                (s.clock(), s.clock(), a.key),
            ).fetchall()
        gone_ids, back = set(gone), set()
        for remote in items.values():
            if (
                remote.deleted or remote.series is None or remote.remote_id in self.dropped
            ):  # or it turned into something that is no event: leave it
                continue
            self._take(remote, gone_ids)
        # Made by us after the token and deleted by someone since: a list of changes may well say nothing about it
        for remote_id in [*gone, *(i for i in unlisted if i not in items and i not in gone)]:
            with s._tx() as db:
                link = s._link(db, "account=? AND remote_id=? AND state='live'", a.key, remote_id)
            if link:  # else it was found again under another id
                # Lists can lag behind a create: ask for the event itself before believing it is gone
                was = "" if remote_id in gone else link.etag
                self._look(link.key, link.remote_id)
                with s._tx() as db:
                    link = s._link(db, "account=? AND remote_id=? AND state='live'", a.key, remote_id)
                if link and link.etag != was:  # back since the list: should it go again, the next has nothing to say
                    back.add(remote_id)
        for key, remote_id, due in aside:
            with s._tx() as db:
                link = s._link(db, "account=? AND key=?", a.key, key)
            if link is None or not (link.reread or link.half) or link.remote_id != remote_id:
                continue  # it was read by now, or goes on with another id
            there = items.get(remote_id)
            if (there and there.deleted) or (changes.full and there is None):
                self._forget_aside(key)
            elif due and there is None:
                try:
                    again = self._ask(remote_id)
                except _PASS:
                    raise
                except Exception as e:
                    self._aside(key, None, e)
                    continue
                if again:
                    self._take(again, gone_ids)
                else:
                    self._forget_aside(key)
                    self._settle(key, None)  # the news that it was deleted is long past
        for key in dict.fromkeys([*keys, *pending]):
            self._settle(key, UNSEEN)
        self._give_back()
        if self.again:
            self.report.waits += 1
            self._finish(a.token, rev)
        else:
            listed = {*unlisted, *(i for i, r in items.items() if not r.deleted)} - self.young - back
            with s._tx() as db:
                db.executemany(
                    "UPDATE sync_links SET listed=0 WHERE account=? AND remote_id=?", [(a.key, i) for i in back]
                )
                db.executemany(
                    "UPDATE sync_links SET listed=1 WHERE account=? AND remote_id=? AND NOT lost",
                    [(a.key, i) for i in listed],
                )
                db.execute(  # it is still there, or there again
                    "UPDATE sync_links SET passed=0 WHERE account=? AND passed<=? AND NOT lost AND NOT reread",
                    (a.key, self.read_at),
                )
                self._finish(changes.token, rev)

    def _passed_through(self, items: Mapping[str, Remote], live: Collection[str]) -> None:
        """A person moved an event here from another calendar, and deleted it here before we had read either. The news
        names an event that we never saw here. That one is said to be missing there, and is no deletion of the event
        where this calendar has one of it besides: see _elsewhere."""
        same = getattr(self.service, "same_id", None)
        gone = [r for i, r in items.items() if r.deleted and i not in live]
        if not same or not gone:
            return
        with self.s._tx() as db:
            for account, *_ in self._siblings(db):
                links = "SELECT key, remote_id FROM sync_links WHERE account=? AND state='live'"
                for key, remote_id in db.execute(links, (account,)).fetchall():
                    for r in (r for r in gone if same(r.remote_id, remote_id)):
                        past = "SELECT at FROM sync_past WHERE account=? AND remote_id=?"
                        was = db.execute(past, (self.a.key, r.remote_id)).fetchone()
                        if not (was and 0 < r.updated <= was[0]):  # else the news is that it was moved from here
                            db.execute(
                                "UPDATE sync_links SET passed=? WHERE account=? AND key=?", (self.read_at, account, key)
                            )

    def _take(self, remote: Remote, gone: set[str]) -> None:
        """One event the service has told of."""
        key = _made_key(f"{remote.uid} {self.a.calendar} {remote.remote_id}")
        try:
            key = self._key_for(remote, gone)
            fresh = self._fresh(key, remote) if key else None
        except _PASS:
            raise
        except Exception as e:
            self._aside(key, remote, e)
            return
        if not key:
            self.again = True
            return
        if fresh:
            self._settle(key, fresh)
        self._ask_later(key, fresh or remote)
        with self.s._tx() as db:  # it was set aside before it was known which event it is
            db.execute(
                "DELETE FROM sync_links WHERE account=? AND remote_id=? AND key!=? AND state='aside'",
                (self.a.key, remote.remote_id, key),
            )

    def _look(self, key: str, remote_id: str) -> None:
        """Asks for an event the list no longer has."""
        try:
            seen = self._ask(remote_id)
        except _PASS:
            raise
        except Exception as e:
            self._aside(key, None, e)
            return
        self._settle(key, seen)
        if seen:
            self._ask_later(key, seen)

    def _ask_later(self, key: str, remote: Remote) -> None:
        """Did the service not let us put right what a person's change left behind there? Nothing of that is news when
        it lets us again, so the event is asked for now and then."""
        with self.s._tx() as db:
            db.execute(
                "UPDATE sync_links SET half=? WHERE account=? AND key=? AND remote_id=? AND state='live'",
                (self.s.clock() + STUCK_SECONDS if remote.half else 0, self.a.key, key, remote.remote_id),
            )

    def _aside(self, key: str, seen: Remote | _Unseen | None, e: Exception) -> None:
        """This event cannot be handled: it is counted and looked at again later, and the others go on."""
        if isinstance(e, _Odd):
            log.warning("family sync: an event in %s cannot be kept here: %s", self.a.name, e)
        else:
            log.error("family sync: an event in %s is set aside", self.a.name, exc_info=e)
        self.report.failed += 1
        s = self.s
        with s._tx() as db:
            link = s._link(db, "account=? AND key=?", self.a.key, key) or _Link(self.a.key, key)
            if link.state != "live" and isinstance(seen, Remote):
                link.state, link.remote_id = "aside", seen.remote_id
            link.why = f"It cannot be kept here: {e}" if isinstance(e, _Odd) else "Something went wrong with it here"
            link.tries += 1
            link.pending, link.reread, link.next_at = True, True, s.clock() + STUCK_SECONDS
            s._save(db, link)

    def _forget_aside(self, key: str) -> None:
        with self.s._tx() as db:
            db.execute("DELETE FROM sync_links WHERE account=? AND key=? AND state='aside'", (self.a.key, key))

    def _fresh(self, key: str, remote: Remote) -> Remote | None:
        """None when it says nothing new. A list can also be older than what we wrote or deleted since: then what
        counts is the event itself."""
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
        if link is None or not remote.etag or link.reread:
            return remote
        if link.state == "live" and remote.etag == link.etag and not link.pending:
            there = canon(remote.series, self.home) if remote.series else None
            if not there or units(there) != link.sr:
                return remote
            if link.before:  # it was read as our change left it: who changes one of its dates from now on has seen that
                with self.s._tx() as db:
                    db.execute("UPDATE sync_links SET before='[]' WHERE account=? AND key=?", (self.a.key, key))
            return None
        if remote.etag in link.old_etags or (link.state == "gone" and remote.etag == link.etag):
            there = self._ask(remote.remote_id)
            if there and link.state == "gone" and there.etag == link.etag and _read_only(there):
                return None  # someone else's meeting: it could not be deleted there, but nobody wants it here
            return there
        return remote

    def _ask(self, remote_id: str) -> Remote | None:
        self.report.reads += 1
        asked = self.s.store.rev
        try:
            remote = self.service.get(remote_id)
        except _PASS:
            raise
        except Exception as e:  # it may have been deleted between two requests; a second look tells
            log.info("family sync: %s: asking for an event again: %r", self.a.service, e)
            asked = self.s.store.rev
            remote = self.service.get(remote_id)
        if remote is None or remote.deleted:
            self.absent.setdefault(remote_id, asked)
            return None
        self.absent.pop(remote_id, None)
        return replace(remote, asked=asked)

    def _still(self, remote_id: str, asked: int) -> None:
        """The service, while it reads the list: this one is there as it was when we asked for it to be deleted. It is
        saved at once, since the rest of the list may not come."""
        with self.s._tx() as db:
            if link := self.s._link(db, "account=? AND remote_id=? AND state='live'", self.a.key, remote_id):
                db.execute(_SIGHT, (self.a.key, remote_id, link.etag, asked, self.s.clock()))

    def _seen(self, remote: Remote, asked: int) -> None:
        """The service has read this one, and still reads others. Of an event that we have never known nothing is saved:
        nobody can have deleted it here, and there may be thousands."""
        row = (self.a.key, remote.remote_id)
        with self.s._tx() as db:
            found = db.execute(
                "SELECT state='live' AND remote_id=? AND etag=? FROM sync_links"
                " WHERE account=? AND (remote_id=? OR key=?) UNION ALL"
                " SELECT 0 FROM sync_past WHERE account=? AND remote_id=?",
                (remote.remote_id, remote.etag, *(self.a.key, remote.remote_id, remote.key or ""), *row),
            ).fetchall()
            if remote.etag and found and not any(same for (same,) in found):
                db.execute("DELETE FROM sync_sights WHERE account=? AND remote_id=? AND etag=''", row)
                db.execute(_SIGHT, (*row, remote.etag, asked, self.s.clock()))

    def _found(self, remote_id: str, dates: dict[str, Any], tz: str, when: float) -> None:
        """What somebody said of dates that our write has just taken from their series there. Here they sleep."""
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND remote_id=? AND state='live'", self.a.key, remote_id)
            if not link or not (hub := self._hub(link.key)):
                return
            ops, at = [], self._hub_time(link.key)
            for d, own in dates.items():
                if has_date(hub.series, d):  # they moved the series, which we are about to read
                    continue
                has = hub.dates.get(d) or {}
                own = {f: v for f, v in own.items() if has.get(f) != v and at(f"o:{d}", f) <= when}
                if own and not has.get("cancelled"):
                    ops.append({"coll": "overrides", "key": f"{link.key}@{d}", "set": _spoken(own), "knew": link.known})
            self._edit(ops, when, tz)

    def _sleeping(self, remote_id: str, tz: str) -> dict[str, dict[str, Any]]:
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND remote_id=? AND state='live'", self.a.key, remote_id)
        if not link or not (hub := self._hub(link.key)):
            return {}
        out = {d: canon_override(hub.series, d, x, self.home) for d, x in hub.dates.items()}
        old = hub.series.tz or self.home
        return {d: recur.rezoned(own, old, tz) for d, own in out.items() if own and not has_date(hub.series, d)}

    def _recall(self, remote_id: str, series: Series, unseen: tuple[str, ...]) -> Series:
        """See `Service.recall`."""
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND remote_id=?", self.a.key, remote_id)
        there = canon(series, self.home)
        if not link or not there:
            return series
        return replace(series, overrides=_as_seen(there, unseen, link, self.home).overrides)

    def _still_there(self, db: sqlite3.Connection, link: _Link) -> bool:
        """So long after we asked for it to be deleted that this can no more be done, and before it got another version.
        Then that delete never arrived, and who changed it since found it there and put nothing back."""
        row = (self.a.key, link.remote_id, link.etag, link.deleting + LATE_SECONDS if link.deleting else 0)
        found = db.execute("SELECT 1 FROM sync_sights WHERE account=? AND remote_id=? AND etag=? AND at>=?", row)
        return bool(link.etag) and found.fetchone() is not None

    def _dealt_with(self, db: sqlite3.Connection, remote_id: str) -> None:
        """What we saw of it is in its link now. From here on the same version again is news: it was put back."""
        db.execute("DELETE FROM sync_sights WHERE account=? AND remote_id=?", (self.a.key, remote_id))

    # the hub

    def _changed_here(self, since: int) -> list[str]:
        """The events with an edit after this revision, their own or on one of their dates."""
        keys: dict[str, None] = {}
        for coll, key in self.s.store.changes_since(since):
            if coll == "events":
                keys[key] = None
            elif coll == "overrides":
                keys[key.rpartition("@")[0]] = None
        return list(keys)

    def _hub(self, key: str) -> _Hub | None:
        record = self.s.store.get("events", key)
        if record is None:
            return None
        dates = self.s.store.overrides(key)
        fields = {f: record.get(f) or "" for f in ("title", "start", "end", "tz", "location", "notes", "rrule")}
        series = canon(Series(**fields, overrides=dates, second=record.get("second") or []), self.home)
        return _Hub(record, dates, series) if series else None

    def _older(self, key: str, remote: Remote) -> bool:
        """Whether the event was deleted here after we asked for this. What was read then is what was there before, and
        says nothing of what anybody did about the delete: it is no event that was put back."""
        r = self.s.store.record("events", key)
        return r is not None and remote.asked is not None and remote.asked < r.gone

    def _was_here(self, key: str) -> Units:
        """What a deleted event was, with the dates that went with it."""
        r = self.s.store.record("events", key)
        if r is None or not r.gone:
            return {}
        dates = self.s.store.overrides(key, r.gone)
        fields = {f: r.fields.get(f) or "" for f in ("title", "start", "end", "tz", "location", "notes", "rrule")}
        series = canon(Series(**fields, overrides=dates, second=r.fields.get("second") or []), self.home)
        return units(series) if series else {}

    def _heir(self, key: str) -> str:
        """The event this one has become: "this and all later dates" from its first date on deletes it here and makes
        another in its place, and the store gives that one every edit of the old. Empty: none."""
        found = self.s.store.heir(key)
        return "" if found == key else found

    def _edit(
        self, ops: list[dict[str, Any]], updated: float = 0.0, tz: str = "", cancelled: Collection[str] = ()
    ) -> None:
        """`updated`: when it was changed there, for when another calendar has the same part changed too. `tz`: of the
        times, should what they are written into have another one. `cancelled`: see `cancelled_there`. All that a
        calendar says comes in here, so no other date can become cancelled, whatever went wrong before."""
        if guesses := [op for op in ops if (op.get("set") or {}).get("cancelled") and op["key"][-10:] not in cancelled]:
            log.error("%s: not cancelled, nobody is seen to have: %s", self.a.key, [op["key"] for op in guesses])
            ops = [op for op in ops if op not in guesses]
        if not ops:
            return
        now = self.s.clock()
        self.report.hub += len(ops)
        at = min(updated, now) if updated > 0 else now
        for result in self.s.store.apply(f"sync:{self.a.key}", ops, now=at, tz=tz or None):
            if "error" in result:
                raise _Odd(str(result["error"]))

    def _read(self, key: str) -> _Hub:
        if (hub := self._hub(key)) is None:
            raise RuntimeError("an edit did not reach its event")
        return hub

    def _hub_time(self, key: str) -> Callable[[str, str], float]:
        """When people last changed a part of an event here."""
        s, cache = self.s, {}

        def times(coll: str, k: str) -> dict[str, float]:
            if (coll, k) not in cache:
                cache[coll, k] = s.store.field_times(coll, k) or {}
            return cache[coll, k]

        def at(unit: str, f: str) -> float:
            if unit.startswith("o:"):
                t = times("overrides", f"{key}@{unit[2:]}")
                names = ("start", "end", "second", "all_day") if f == "start" else (f,) if f in t else tuple(t)
                return max((t.get(n, 0.0) for n in names), default=0.0)
            t = times("events", key)
            return max(t.get(n, 0.0) for n in _FIELDS_OF.get(unit, (unit,)))

        return at

    def _bring(
        self,
        key: str,
        hub: _Hub | None,
        want: Series,
        people: bool,
        updated: Callable[[str], float],
        link: _Link | None = None,
        had: Units | None = None,
        cancelled: Collection[str] | None = None,
    ) -> Series:
        """Makes the event here like `want`. What it became: the store has the last word on what fits together.
        `link`: of a merge. A date that was asleep here, and that the series has now, wakes up with all it had: `want`
        says nothing about it, unless that side showed it up to now, and somebody has taken it away there.
        `had`: of an event that was deleted here, what that side had until now. Dates it had not heard of come back.
        `cancelled`: the dates that a person cancelled there. None: `want` is what was read there, as it is."""
        record = hub.record if hub else {}
        slept = set() if hub else self._slept(key)
        now = units(hub.series) if hub else {}
        target = units(want)
        out = outward(want)
        put: dict[str, Any] = {f: getattr(out, f) for f in ("title", "location", "notes") if now.get(f) != target[f]}
        if now.get("when") != target["when"]:
            put |= {"start": out.start, "end": out.end, "all_day": out.all_day, "tz": out.tz, "second": out.second}
        if now.get("rrule") != target["rrule"] or ("start" in put and record.get("rrule")):
            put["rrule"] = out.rrule  # said again with a new start, or the store would move it along
        if people and self.a.person and self.a.person not in (record.get("people") or []):
            put["people"] = [*(record.get("people") or []), self.a.person]
        if put:
            self._edit([{"coll": "events", "key": key, "set": put}], updated(""))
        got = self._read(key)
        if link and hub:
            want = self._as_named(link, hub, want, got)
        ops = []
        for d in sorted({*got.series.overrides, *want.overrides}):
            if link and hub and d not in want.overrides and d not in hub.series.overrides:
                record = self.s.store.record("overrides", f"{key}@{d}")
                if f"o:{d}" not in link.sr or (record and record.rev > link.known):
                    continue
            unheard = not hub and had and f"o:{d}" not in had
            if (d in slept or unheard) and d not in want.overrides:
                continue
            if (op := self._date_op(key, d, got, want)) is not None:
                ops.append(op)
        for op in ops:
            dead = cancelled_there(target, {}) if cancelled is None else cancelled
            self._edit([op], updated(f"o:{op['key'][-10:]}"), cancelled=dead)
        if ops:
            got = self._read(key)
        return got.series

    @staticmethod
    def _as_named(link: _Link, hub: _Hub, want: Series, got: _Hub) -> Series:
        """What somebody here named for one date is the date's own, also when it was just what its series said. It did
        not show, so the other side knows nothing of it, and has not taken it away by giving the series another."""
        dates = dict(want.overrides)
        for d, now in got.series.overrides.items():
            own, was, there = (x.get(d) or {} for x in (want.overrides, hub.series.overrides, hub.dates))
            sr = link.sr.get(f"o:{d}") or {}
            if any(x.get("cancelled") for x in (own, was, now, sr)):
                continue
            for part in PARTS.values():
                if there.get(part[0]) is not None and not any(f in x for x in (own, was, sr) for f in part):
                    dates[d] = (dates.get(d) or {}) | {f: now[f] for f in part if f in now}
        return replace(want, overrides={d: own for d, own in dates.items() if own})

    def _beneath(self, link: _Link, key: str, hub: _Hub, d: str) -> dict[str, Any]:
        """What people gave a date here before it was cancelled here, that the other side has yet to hear of."""
        said = {f: v for f, v in (hub.dates.get(d) or {}).items() if f in SYNCED and f != "cancelled"}
        own = canon_override(hub.series, d, said, self.home)
        k = f"{key}@{d}"
        news = [p for p in PARTS.values() if self.s.store.field_rev("overrides", k, p) > max(link.known, 0)]
        return {f: own.get(f) for p in news for f in p}

    def _slept(self, key: str) -> set[str]:
        """The dates that a deleted event had something for, and that its series did not have when it went."""
        r = self.s.store.record("events", key)
        if r is None or not r.gone or not r.fields.get("rrule"):
            return set()
        series = Series(**{f: r.fields.get(f) or "" for f in ("title", "start", "end", "tz", "rrule")})
        return {d for d in self.s.store.overrides(key, r.gone) if not has_date(series, d)}

    def _date_op(self, key: str, d: str, got: _Hub, want: Series) -> dict[str, Any] | None:
        own, has = want.overrides.get(d), got.dates.get(d) or {}
        if got.series.overrides.get(d) == own:
            return None
        k = f"{key}@{d}"
        shown = got.series.overrides.get(d) or {}
        # Named here, and just what the series says: the other side knows nothing of it, and has not taken it away
        named = not shown.get("cancelled") and any(
            has.get(p[0]) is not None and p[0] not in shown for p in PARTS.values()
        )
        if own is None and not named and all(f in SYNCED or v in (None, "", []) for f, v in has.items()):
            return {"coll": "overrides", "key": k, "delete": True}
        if own and own.get("cancelled"):
            return {"coll": "overrides", "key": k, "set": {"cancelled": True}}
        own = own or {}
        put: dict[str, Any] = {"cancelled": None}
        for part in PARTS.values():  # what is as it was stays as it was said: 02:30 when the clocks skip it
            # Of a cancelled one it does not show what its record still says from before
            if shown.get("cancelled") or any(own.get(f) != shown.get(f) for f in part):
                put |= {f: own.get(f) for f in part if f in own or f in has}
                if "start" in part:
                    put["all_day"] = len(own["start"]) == 10 if "start" in own else None
        return {"coll": "overrides", "key": k, "set": put}

    # finding what belongs together

    def _key_for(self, remote: Remote, gone: set[str]) -> str:
        """The key of the event a remote one is, or is to be. Links the two when the id is new."""
        s, a = self.s, self.a
        with s._tx() as db:
            link = s._link(db, "account=? AND remote_id=? AND state='live'", a.key, remote.remote_id)
            if link:
                if remote.mark and remote.mark != link.born and self._moved_from(db, remote, link.key):
                    link.made, link.linked_at = False, s.clock()  # a file with the UID of ours has taken its place
                    s._save(db, link)
                return link.key
            key = remote.key if remote.key and _KEY.fullmatch(remote.key) else ""
            key = _NAMED.sub("", key)  # see _name and _write
            from_other = self._moved_from(db, remote, key)
        if from_other:
            return self._moved_here(from_other, remote, gone)
        with s._tx() as db:
            # One that was deleted there and put back has its id still, whatever became of it here
            past = db.execute(
                "SELECT key, sr FROM sync_past WHERE account=? AND remote_id=?", (a.key, remote.remote_id)
            ).fetchone()
            key = past[0] if past else key  # its mark can be that of the event it was copied from
            if key and not past:
                # A copy that came in before is known by the key it got. That matters when the calendar is linked anew:
                # it can have our mark like the first one, and either may be listed first
                own = (_made_key(remote.uid), _made_key(f"{remote.uid} {a.calendar} {remote.remote_id}"))
                key = next((k for k in own if remote.uid and s.store.record("events", k)), key)
            if not key and remote.uid:
                row = db.execute(
                    "SELECT key FROM sync_links WHERE uid=? AND state='live' ORDER BY made, linked_at LIMIT 1",
                    (remote.uid,),
                ).fetchone()
                key = row[0] if row else ""
            back = bool(past)
            key = key or _made_key(remote.uid or f"{a.service} {a.calendar} {remote.remote_id}")
            old = s._link(db, "account=? AND key=?", a.key, key)
            late = self._late(db, key, remote)
            if late and self._hub(key) is None:
                # See _both. What we have there goes first
                return "" if old and old.state == "live" else key
            if back and old and old.state == "new" and old.intents:  # may have been made, or will be
                self._past(db, _ORPHAN + key, key, old.intents)
            older = self._older(key, remote)
            if back and old and old.state == "gone" and older:  # it was put back here as well, and deleted after that
                old.state, old.etag = "new", ""
            if back and old and old.state == "new" and self._hub(key) is None and not older:
                there = canon(remote.series, self.home) if remote.series and not remote.born else None
                if there and any(i and not changed(there, i) for i in old.intents):
                    self.report.kept += 1  # the same file again: perhaps it is only ours that arrived
                self._gone(db, old)  # deleted here, and since then put back there: it comes in again
            began = _began(json.loads(past[1]), remote, self.home) if past else {}
            same = old and old.state == "gone" and (old.remote_id, old.etag) == (remote.remote_id, remote.etag)
            if same and _read_only(remote):
                return key  # it was deleted here, and could not be there: no news, unless it has changed (_fresh)
            heir = "" if old and old.state in ("new", "live") else self._heir(key)
            # Someone copied it there, our mark and all, before it was deleted. A restored one keeps the UID, a copy
            # does not; with a create of ours that has no answer yet nobody knows.
            known = old.uid if old and old.state != "new" else ""
            copied = remote.key and remote.uid and known not in ("", remote.uid) and not back
            # Another one of the same making as the one we know, or knew: a copy, also when that one is gone
            twin = old and remote.born and remote.born == old.born and remote.remote_id != old.remote_id and not back
            copied = copied or twin
            # One of ours, made without an answer. Late, or deleted by someone before we saw it and put back: nobody can
            # know. So it goes only where the event stays all the same, in the one we have there.
            # An Apple file has a UID that we gave it, and a copy has another: ours as well, though the real invitation
            # has come by itself since and is the one we know
            mine = remote.born != old.born if old and remote.born else remote.uid == f"{remote.key}{OUR_UID}"
            second = bool(copied and old and mine)
            if second and old.state == "live" and not old.etag:
                return ""  # what we have there has to be read first
            orphan = self._orphan(db, key, old, remote) if second else None
            if heir and not copied:  # put back there by someone, but the key means another event now
                again = self._again(db, key)
                link = s._link(db, "account=? AND key=?", a.key, again)
                if link is None or link.state != "live":
                    return again
                if back:  # it was put back elsewhere first, and we have made it here since
                    key, old, heir = again, link, ""
            if (heir or copied) and orphan is None:
                return _made_key(f"{remote.uid} {a.calendar} {remote.remote_id}")
            if back and old and old.state == "new" and not old.sr:  # where it left off
                old.sh, old.sr, old.intents = dict(began), dict(began), []
                s._save(db, old)
        if old and old.state == "new" and old.intents and not remote.key and not back:
            with s._tx() as db:  # the invitation itself, while a copy we asked for may be on its way
                self._past(db, _ORPHAN + key, key, old.intents)
        if old is None or old.state != "live":
            return key
        # One event, two ids. The old one is gone, or a copy of ours that the real invitation now replaces, or it is
        # an event of its own (someone copied it, and our mark with it).
        if old.remote_id in gone or (there := self._ask(old.remote_id)) is None:
            if late:
                return ""  # somebody has deleted the one we know: that comes first, see _lost
            gone.discard(old.remote_id)
        elif orphan is not None and self._hub(key) is None:
            return ""  # the one we have there goes first, and this one comes in after that
        elif orphan is not None:
            self._save_from_second(key, orphan, remote)
            self.report.writes += 1
            with contextlib.suppress(Changed):
                self.service.delete(remote)
                self.dropped.add(remote.remote_id)
            return ""
        elif back and old.made and there.etag != old.etag:
            return ""  # what is new in the one we made in its place comes first
        elif old.made and (back or not remote.key):
            self.report.writes += 1
            try:
                self.service.delete(there)
            except Changed:
                return ""  # next time
            self.dropped.add(old.remote_id)
        else:
            other = _made_key(f"{remote.uid} {a.calendar} {remote.remote_id}")
            with s._tx() as db:
                link = s._link(db, "account=? AND key=?", a.key, other)
            return other if link is None or link.state != "live" else ""
        with s._tx() as db:
            db.execute(
                "UPDATE sync_links SET remote_id=?, etag='', old_etags='[]' WHERE account=? AND key=?",
                (remote.remote_id, a.key, key),
            )
            if back or orphan is not None:
                # Deleted here: then it was put back since
                here = json.dumps((began or orphan or {}) if self._hub(key) or older else {})
                db.execute(
                    "UPDATE sync_links SET sh=?, sr=?, intents='[]' WHERE account=? AND key=?",
                    (here, here, a.key, key),
                )
        return key

    def _siblings(self, db: sqlite3.Connection) -> list[tuple[str, str, float]]:
        """The other linked calendars of the same login: an event can be moved there. → key, state, read_at. The state
        is `closed` for one that is gone for good at the service."""
        found = db.execute(
            "SELECT key, CASE WHEN closed>=? AND state IN ('login', 'away') THEN 'closed' ELSE state END, read_at"
            " FROM sync_accounts WHERE service=? AND login=? AND key!=?",
            (GONE, self.a.service, self.a.login, self.a.key),
        )
        return [tuple(r) for r in found.fetchall()]

    def _moved_from(self, db: sqlite3.Connection, remote: Remote, key: str) -> _Link | None:
        """The link of the same event in another calendar of this login: a person has moved it here, or it is in both.
        The same one: the UID says so, and of what we made also its mark, where it still has one: older
        versions gave it one UID in two calendars."""
        if not remote.uid:
            return None
        mark, live, past = remote.mark or remote.born, [], []
        siblings = [account for account, *_ in self._siblings(db)]
        for account in siblings:
            if link := self.s._link(db, "account=? AND uid=? AND state='live'", account, remote.uid):
                live.append(link)
        for account in [*siblings, self.a.key] if siblings else []:
            rows = db.execute(
                "SELECT at, remote_id, key, sr, born, missing FROM sync_past WHERE account=? AND uid=?",
                (account, remote.uid),
            )
            for at, remote_id, k, sr, born, missing in rows.fetchall():
                was = json.loads(sr)
                link = _Link(account, k, "gone", remote_id, uid=remote.uid, born=born, sh=was, sr=was)
                link.linked_at, link.missed = at, bool(missing)
                past.append(link)
        if past and (own := self.s._link(db, "account=? AND uid=? AND state='live'", self.a.key, remote.uid)):
            own.linked_at = max(own.linked_at, self.a.read_at)  # it was here when we last read all
            past.append(own)
        for link in [*live, *sorted(past, key=lambda k: -k.linked_at)]:
            if not key or (link.key == key and (not mark or not link.born or link.born == mark)):
                if link.account == self.a.key and (link.state == "live" or link.remote_id == remote.remote_id):
                    return None  # it was here last, and somebody has put it back, or it went and came between two looks
                return link
        return None

    def _moved_here(self, other: _Link, remote: Remote, gone: set[str]) -> str:
        """It stays the event that it is here, with what each side has said since the other calendar was read. What we
        had made of it here goes."""
        s, a, key = self.s, self.a, other.key
        with s._tx() as db:
            old, hub = s._link(db, "account=? AND key=?", a.key, key), self._hub(key)
        there = None
        if old and old.state == "live" and old.remote_id not in gone:
            there = self._ask(old.remote_id)
        if there and old:
            if there.etag != old.etag:
                return ""  # what is new in the one we have here comes first
            if old.made:
                self.report.writes += 1
                try:
                    self.service.delete(there)
                except Changed:
                    return ""
                self.dropped.add(old.remote_id)
            elif hub is None:
                return ""  # that one goes first
            else:  # the event itself is here, and this is what we had made of it there
                self._save_from_second(key, other.sr, remote)
                with s._tx() as db:  # there it is made again. Saved first, or this delete could look like a person's
                    self._past(db, other.remote_id, key, other.sr, other, missing=True)
                    db.execute(
                        "UPDATE sync_links SET state='new', remote_id='', etag='', old_etags='[]', uid='', sh='{}',"
                        " sr='{}', intents='[]', pending=1, next_at=0, lost=0 WHERE account=? AND key=? AND uid=?",
                        (other.account, key, other.uid),
                    )
                    db.execute(
                        "DELETE FROM sync_links WHERE account=? AND key=? AND state='new'"
                        " AND NOT (SELECT mirror FROM sync_accounts a WHERE a.key=sync_links.account)",
                        (other.account, key),
                    )
                self.report.writes += 1
                with contextlib.suppress(Changed):
                    self.service.delete(remote)
                    self.dropped.add(remote.remote_id)
                return ""
        elif old:
            gone.discard(old.remote_id)
        with s._tx() as db:
            if old and old.state == "live" and old.sr:
                self._past(db, old.remote_id, key, old.sr, old, there is None)
            new = _Link(a.key, key, state="live", remote_id=remote.remote_id, uid=remote.uid, linked_at=s.clock())
            new.moved = max(remote.stamp, 1.0)  # 1: nobody says when
            # Deleted here because it was missing there: then it was not deleted, and comes in again. But it was missing
            # there before somebody deleted it here: then it is to go here too
            if hub or other.state == "live" or other.missed:
                new.sh, new.sr, new.known = dict(other.sh), dict(other.sr), other.known
            s._save(db, new)
            people = (hub.record.get("people") or []) if hub else []
            if hub and a.person and a.person not in people and not remote.key and not (old and old.sr):
                # As when it is seen here for the first time. Nobody there has said it: it is no edit of theirs
                self._edit([{"coll": "events", "key": key, "set": {"people": [*people, a.person]}}], remote.updated)
            # A list of changes there may not say that it is gone. So it is asked for by itself
            where = (other.account, key)
            db.execute("UPDATE sync_links SET listed=0 WHERE account=? AND key=? AND state='live'", where)
            db.execute("UPDATE sync_accounts SET next_at=0 WHERE key=? AND state='ok'", where[:1])
        s._bell.set()
        return key

    def _give_back(self) -> None:
        """A person moved the one of an event in a calendar that holds all to this one, which holds only its own, and
        had it as well; and moved that the other way, all before we had read either. What was moved last says where the
        event is to be now: when it was not moved here, the one here goes. When nobody can know, it stays in both."""
        with self.s._tx() as db:
            links = [self.s._link(db, "account=? AND key=?", self.a.key, key) for key in self._exchanged(db)]
        for link in links:
            try:
                there = self._ask(link.remote_id)
                if (there and there.etag != link.etag) or self._hub(link.key) is None:
                    continue
                self.report.writes += 1
                if there:
                    self.service.delete(there)
            except _PASS:
                raise
            except Exception as e:  # somebody has just changed it, or it cannot be deleted: it stays
                log.info("family sync: %s: an event stays where it was moved from: %s", self.a.service, e)
                continue
            with self.s._tx() as db:
                self._past(db, link.remote_id, link.key, link.sr)
                db.execute("DELETE FROM sync_links WHERE account=? AND key=?", (self.a.key, link.key))

    def _exchanged(self, db: sqlite3.Connection) -> list[str]:
        """The events of which the one here is to go, see `_give_back`."""
        found = db.execute(
            "SELECT x.key FROM sync_links x JOIN sync_links y ON y.key=x.key AND y.account!=x.account"
            " JOIN sync_accounts a ON a.key=y.account WHERE x.account=? AND x.state='live' AND x.moved>1 AND NOT x.made"
            " AND NOT x.pending AND a.mirror AND a.service=? AND a.login=? AND y.state='live' AND y.moved>x.moved"
            " AND NOT y.made AND NOT y.pending AND a.read_at>x.linked_at",  # there still, after that
            (self.a.key, self.a.service, self.a.login),
        )
        return [] if self.a.mirror else [key for (key,) in found.fetchall()]

    # one event

    def _settle(self, key: str, seen: Remote | _Unseen | None) -> None:
        """Reads, merges and writes until both sides have the same, or it is somebody else's turn."""
        if self.s._stopping.is_set() or self.a.key in self.s._removed:
            raise _Leave
        if seen is UNSEEN and self.a.mirror:
            with self.s._tx() as db:
                link = self.s._link(db, "account=? AND key=?", self.a.key, key)
                back = link and link.state == "gone" and link.remote_id and self._hub(key)
                if back and self.s._link(db, "account=? AND remote_id=? AND state='live'", self.a.key, link.remote_id):
                    back = None  # that one is another event here by now
            if link and back:  # put back here: perhaps it could not be deleted there, or is back there too
                try:
                    seen = self._ask(link.remote_id) or UNSEEN
                except _PASS:
                    raise
                except Exception as e:
                    self._aside(key, None, e)
                    return
        at_once = True
        for _ in range(_TRIES):
            try:
                if seen is UNSEEN:
                    seen = self._unread(key)
            except ServiceDown as e:
                self._no_answer(key, e)
                return
            except _PASS:
                raise
            except Exception as e:
                self._aside(key, None, e)
                return
            try:
                plan = self._meet(key, seen)
            except _PASS:
                raise
            except Exception as e:
                self._aside(key, seen, e)
                return
            if plan is None:
                return
            self.report.writes += 1
            asked = self.s.store.rev
            try:
                got = self._write(key, plan)
            except Changed as e:
                if plan.kind == "delete" and e.left:
                    self._save_what_is_left(key, e.left)
                    return
                if plan.kind == "delete" and not plan.asked:  # else the one before may have been done all the same
                    self._not_deleted(key)
                if plan.kind == "create" or plan.remote is None:
                    seen = UNSEEN
                else:
                    if e.gone:
                        self.absent.setdefault(plan.remote.remote_id, asked)
                    try:
                        seen = None if e.gone else self._ask(plan.remote.remote_id)
                    except _PASS:
                        raise
                    except Exception as fault:
                        self._aside(key, plan.remote, fault)
                        return
                continue
            except sqlite3.Error:
                raise
            except Denied:
                if plan.kind == "delete" and not plan.asked:
                    self._not_deleted(key)
                raise
            except ServiceDown as e:
                if plan.kind == "delete" and not e.undone:
                    self._deletes(key)
                elif plan.kind == "delete" and not plan.asked:
                    self._not_deleted(key)  # the service says so: what comes next is no doubt of ours
                if type(e).__name__ == "Refused":  # Outlook's: no use in asking again
                    self._failed(key, str(e), at_once=True)
                    return
                if at_once and plan.kind in ("create", "delete") and e.retry_after is None:
                    # Perhaps it was done, and only the answer was lost. The sooner we know, the less can happen to it
                    at_once, seen = False, UNSEEN
                    continue
                self._no_answer(key, e)
                return
            except _Stop:
                raise
            except Exception as e:  # this event only: the service refuses it, or the adapter has a fault
                if type(e).__name__ == "Refused" and plan.kind == "delete" and not plan.asked:
                    self._not_deleted(key)
                log.warning("family sync: %s: an event was not taken: %s: %s", self.a.service, type(e).__name__, e)
                self._failed(key, str(e) if type(e).__name__ == "Refused" else "it was not taken.", at_once=True)
                return
            self.in_a_row = 0
            try:
                if self._landed(key, plan, got) or got is None:
                    return
            except _PASS:
                raise
            except Exception as e:  # what was sent is known, and it is read again
                self._aside(key, got, e)
                return
            seen = got
        self._failed(key, "It keeps changing there while it is being written.")  # next time, and later now and then

    def _no_answer(self, key: str, e: ServiceDown) -> None:
        self._failed(key, str(e))
        self.in_a_row += 1
        if e.retry_after is not None or self.in_a_row >= _IN_A_ROW:
            raise _Stop(str(e), e.retry_after) from None

    def _unread(self, key: str) -> Remote | _Unseen | None:
        """What is there now, when we only know that it was made there, and not which version it is."""
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
        return self._ask(link.remote_id) if link and link.state == "live" and not link.etag else UNSEEN

    def _has(self, db: sqlite3.Connection, account: str, remote_id: str) -> bool:
        """Whether this very event is known to be in another calendar, where one id is one event in all of them."""
        row = db.execute(
            "SELECT 1 FROM sync_links WHERE account=? AND state='live' AND remote_id=?", (account, remote_id)
        )
        return getattr(self.service, "one_mailbox", False) and row.fetchone() is not None

    def _name(self, key: str) -> str:
        """The name of an event that we make, of which the service makes its id: another one in each calendar of a
        login, and another one when that one was moved away. A person can move an event to where we have made one of
        it, and then the two must not be one. The same as long as nothing was moved: a create can be asked for twice."""
        with self.s._tx() as db:
            first = db.execute(
                "SELECT MIN(rowid)=(SELECT rowid FROM sync_accounts WHERE key=?) FROM sync_accounts"
                " WHERE service=? AND login=?",
                (self.a.key, self.a.service, self.a.login),
            ).fetchone()[0]
            (moved,) = db.execute(
                "SELECT COUNT(*) FROM sync_past WHERE account=? AND key=? AND missing", (self.a.key, key)
            ).fetchone()
        if (first and not moved) or len(key) > 100:
            return key
        tag = hashlib.sha256(self.a.calendar.encode()).hexdigest()[:6]
        return f"{key}..c{tag}" + (f"-{moved}" if moved else "")

    def _write(self, key: str, plan: _Plan) -> Remote | None:
        if plan.kind == "delete":
            assert plan.remote
            self.service.deletes = lambda: self._deletes(key)
            try:
                self.service.delete(plan.remote)
                plan.missing = getattr(self.service, "was_gone", False) and not plan.asked
            finally:
                self.service.deletes = None
            return None
        assert plan.series
        if plan.kind == "create":
            self.service.made = lambda remote_id, born: self._made(key, remote_id, born)
            self.service.used = lambda remote_id: self._used(key, remote_id)
            self.service.creates = lambda mark, remote_id: self._creates(key, mark, remote_id)
            self.service.extra = self._extra(key)
            name = self._name(key)
            for n in range(1, 10):  # a copy there may carry our key, and is an event of its own here
                got = self.service.create(name if n == 1 else f"{name[:110]}..{n}", plan.series)
                with self.s._tx() as db:
                    row = db.execute(
                        "SELECT 1 FROM sync_links WHERE account=? AND remote_id=? AND state='live' AND key!=?",
                        (self.a.key, got.remote_id, key),
                    ).fetchone()
                    # Nor is it ours when the service gives us the one that we made in another calendar
                    row = row or next((x for x, *_ in self._siblings(db) if self._has(db, x, got.remote_id)), None)
                if row is None:
                    return got
            raise RuntimeError("every name for it is taken")
        assert plan.remote
        self.service.acted = False
        try:
            return self.service.update(plan.remote, plan.series)
        except Exception as e:
            if not self.service.acted and not plan.asked:
                self._not_changed(key)
            # What arrived in one that somebody had just deleted, that person has not seen: the change still wins
            if self.service.arrived and not (isinstance(e, Changed) and e.gone):
                self._partly(key, plan.series)
            raise

    def _failed(self, key: str, why: str, at_once: bool = False) -> None:
        self.report.failed += 1
        s = self.s
        with s._tx() as db:
            link = s._link(db, "account=? AND key=?", self.a.key, key)
            if link is None:
                return
            link.tries += 1
            if at_once or link.tries >= STUCK_AFTER:
                link.why, link.next_at = why, s.clock() + STUCK_SECONDS
            s._save(db, link)

    def _landed(self, key: str, plan: _Plan, got: Remote | None) -> bool:
        """Saves that a write arrived. False: the service answered with something else than was sent; look again."""
        s = self.s
        with s._tx() as db:
            link = s._link(db, "account=? AND key=?", self.a.key, key)
            assert link
            link.tries, link.why, link.next_at, link.pending, link.reread = 0, "", 0.0, False, False
            if got is None:
                self._gone(db, link, plan.missing)
                return True
            link.made = link.made or link.state == "new"
            self._know(db, link, got)
            if plan.kind == "create":
                self.young.add(got.remote_id)
            assert plan.series
            sent = units(_must(canon(plan.series, self.home)))
            there = units(_must(canon(got.series or plan.series, self.home)))
            earlier = [*link.intents[:-1], *self._first_seen(db, key, got)]
            was, link.sh, link.sr = link.sr, dict(sent), dict(sent)
            link.known = link.sent
            done = True
            for n in _names(sent, there):
                mine, theirs = sent.get(n), there.get(n)
                if mine == theirs:
                    continue
                if link.rewrites.get(n) == [mine, theirs] or (n == "when" and _same_zone(mine, theirs)):
                    link.sr[n] = theirs  # its way of saying the same
                    continue
                done = False
                if any(theirs == i.get(n) for i in earlier):
                    link.sh[n] = link.sr[n] = theirs  # what we sent before; now it gets the new
                    link.pending = True
                else:  # it made this of ours, or someone was quick: take it, once
                    link.rewrites[n] = [mine, theirs]
            link.intents = []
            _went_on(link, was)  # also if this is all: a date saved there just before shows in the next reading
            s._save(db, link)
            return done

    def _know(self, db: sqlite3.Connection, link: _Link, remote: Remote) -> None:
        if link.etag and link.etag != remote.etag:
            link.old_etags = [*[e for e in link.old_etags if e != link.etag], link.etag][-8:]
        link.born = remote.mark or remote.born or (link.born if link.remote_id == remote.remote_id else "")
        if link.state != "live" or link.remote_id != remote.remote_id:
            link.state, link.linked_at, link.listed = "live", self.s.clock(), False
        link.remote_id, link.etag, link.raw = remote.remote_id, remote.etag, remote.raw
        link.uid, link.updated = remote.uid or link.uid, remote.updated
        link.old_etags = [e for e in link.old_etags if e != link.etag]
        link.missed, link.lost = False, 0.0
        self._dealt_with(db, remote.remote_id)

    def _past(
        self,
        db: sqlite3.Connection,
        remote_id: str,
        key: str,
        sr: Any,
        link: _Link | None = None,
        missing: bool = False,
    ) -> None:
        """`link`: of the one it was, which a person may move to another calendar. `missing`: it was so before anybody
        deleted it here."""
        now, of = self.s.clock(), (link.uid, link.born) if link else ("", "")
        db.execute("DELETE FROM sync_past WHERE at<?", (now - _PAST,))
        db.execute(
            "INSERT OR REPLACE INTO sync_past (account, remote_id, key, sr, at, uid, born, missing)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (link.account if link else self.a.key, remote_id, key, json.dumps(sr), now, *of, missing),
        )

    def _made(self, key: str, remote_id: str, born: str) -> None:
        """Saved before anything else is asked: our create was answered, and this is it. Which version it is, and
        whether its single dates have been written, is not known yet; then it is read first (`_unread`)."""
        self.young.add(remote_id)
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
            if link is None or not link.intents or link.state == "live":
                return
            if self.s._link(db, "account=? AND remote_id=? AND state='live'", self.a.key, remote_id):
                return  # a copy that has the name of ours: it is an event of its own (_write)
            sent = link.intents[-1]
            link.state, link.linked_at, link.listed, link.made = "live", self.s.clock(), False, True
            link.remote_id, link.etag, link.old_etags, link.uid, link.raw = remote_id, "", [], "", None
            link.born, link.missed = born, False
            db.execute("UPDATE sync_creates SET known=1 WHERE account=? AND mark=?", (self.a.key, born))
            link.sh, link.sr, link.pending = dict(sent), dict(sent), True
            link.known = link.sent
            self.s._save(db, link)

    def _creates(self, key: str, mark: str, remote_id: str) -> None:
        """Saved before it is asked for: what is sent now carries this mark."""
        now = self.s.clock()
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
            sent = json.dumps(link.intents[-1] if link and link.intents else {})
            db.execute("DELETE FROM sync_creates WHERE at<?", (now - _PAST,))
            db.execute("INSERT INTO sync_creates VALUES (?,?,?,?,?,?,0)", (self.a.key, mark, key, sent, now, remote_id))

    def _first_seen(self, db: sqlite3.Connection, key: str, remote: Remote) -> list[Units]:
        """What was sent with the create that made this, when we had not heard of it before. From now on we have."""
        if not remote.mark:
            return []
        row = db.execute(
            "SELECT sent FROM sync_creates WHERE account=? AND mark=? AND key=? AND NOT known",
            (self.a.key, remote.mark, key),
        ).fetchone()
        db.execute("UPDATE sync_creates SET known=1 WHERE account=? AND mark=?", (self.a.key, remote.mark))
        return [json.loads(row[0])] if row and row[0] != "{}" else []

    def _was_there(self, db: sqlite3.Connection, remote_id: str) -> bool:
        row = db.execute("SELECT 1 FROM sync_past WHERE account=? AND remote_id=?", (self.a.key, remote_id))
        return row.fetchone() is not None

    def _late(self, db: sqlite3.Connection, key: str, remote: Remote) -> bool:
        """Whether this is a create of ours that got no answer, and a later one was answered. What that one made was
        deleted, and this one was still on its way: nobody has changed it, and nobody has told us that it was there."""
        if not remote.mark or not remote.series:
            return False
        if remote.born and self._was_there(db, remote.remote_id):
            return False  # each has an id of its own, and this one is not new to us
        rows = db.execute(
            "SELECT mark=?, known, sent, at FROM sync_creates WHERE account=? AND key=? ORDER BY rowid",
            (remote.mark, self.a.key, key),
        ).fetchall()
        while rows and not rows[0][0]:
            rows.pop(0)
        if not rows or rows[0][1] or not any(r[1] for r in rows[1:]):
            return False
        this = rows[0]
        # A file has the time we wrote in it, and an app that saves it writes its own
        saved = not remote.born and abs(remote.updated - this[3]) >= 2
        there = canon(remote.series, self.home)
        return there is not None and not saved and not changed(there, json.loads(this[2]))

    def _used(self, key: str, remote_id: str) -> None:
        """Saved before anything else is sent: what was made with this id did arrive, and somebody has deleted it."""
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
            if link and not self._was_there(db, remote_id):
                self._past(db, remote_id, key, [i for i in link.intents if i])
            db.execute("UPDATE sync_creates SET known=1 WHERE account=? AND key=?", (self.a.key, key))

    def _orphan(self, db: sqlite3.Connection, key: str, old: _Link | None, remote: Remote) -> Units:
        """This is a second one that we made for the event: it was deleted there, made again without an answer, and the
        first was put back. What of it we sent: the rest is what people have changed in it since."""
        row = db.execute(
            "SELECT sr FROM sync_past WHERE account=? AND remote_id=?", (self.a.key, _ORPHAN + key)
        ).fetchone()
        sent = json.loads(row[0]) if row else [old.sr] if old and old.sr else []
        return _began(sent, remote, self.home)

    def _save_from_second(self, key: str, sent: Units, remote: Remote) -> None:
        """What people have changed in the second one before it is taken away."""
        there = canon(remote.series, self.home) if remote.series else None
        with self.s._tx():
            hub = self._hub(key)
            if hub and there and sent and changed(there, sent):
                link = _Link(self.a.key, key, sh=dict(sent), sr=dict(sent), known=self.s.store.rev)
                self._merge(link, key, hub, remote, there, units(there))

    def _gone(self, db: sqlite3.Connection, link: _Link, missing: bool = False) -> None:
        if link.remote_id and link.sr:  # someone may put it back
            self._past(db, link.remote_id, link.key, link.sr, link, missing)
        if link.raw is not None:
            now, extras = self.s.clock(), json.dumps(self.service.extras(link.raw), ensure_ascii=False)
            db.execute("DELETE FROM sync_extras WHERE at<?", (now - _PAST,))
            db.execute("INSERT OR REPLACE INTO sync_extras VALUES (?,?,?,?)", (link.account, link.key, extras, now))
        link.state, link.pending, link.why, link.intents, link.reread = "gone", False, "", [], False
        link.sh, link.sr, link.raw, link.rewrites, link.before, link.lost, link.passed = {}, {}, None, {}, [], 0.0, 0.0
        self.s._save(db, link)

    def _extra(self, key: str) -> Any:
        """What an event that is to be made there had besides ours before it was deleted there, or what the one has that
        it was split from: alarms, colours."""
        with self.s._tx() as db:
            origins = self.s.store.origins(key)
            for k in [key, *origins]:
                # An event that is back has another key, see _again, and what it had may be saved under either
                same = [k, _made_key(f"{k} again"), *(o for o in origins if _made_key(f"{o} again") == k)]
                for one in same:
                    link = self.s._link(db, "account=? AND key=?", self.a.key, one)
                    if link and link.raw is not None:
                        return self.service.extras(link.raw)
                row = db.execute(
                    f"SELECT extras FROM sync_extras WHERE account=? AND key IN ({','.join('?' * len(same))})"
                    " ORDER BY at DESC",
                    (self.a.key, *same),
                ).fetchone()
                if row:
                    return json.loads(row[0])
        return None

    def _again(self, db: sqlite3.Connection, key: str) -> str:
        """Another key for an event that is back, when edits of its own key would go to the event it became. The same
        in each calendar, and what is known of the event there goes with it: an invitation that could not be deleted
        is still in every calendar."""
        again = _made_key(f"{key} again")
        db.execute("UPDATE OR IGNORE sync_links SET key=? WHERE key=? AND state='gone'", (again, key))
        db.execute("UPDATE sync_past SET key=? WHERE key=?", (again, key))
        db.execute("UPDATE sync_creates SET key=? WHERE key=?", (again, key))
        db.execute("UPDATE OR REPLACE sync_extras SET key=? WHERE key=?", (again, key))
        self.s.store.became(key, again)
        return again

    def _import(self, db: sqlite3.Connection, link: _Link, remote: Remote) -> None:
        """The event as it is there comes in here, whatever is here."""
        series = canon(remote.series, self.home) if remote.series else None
        if series is None:
            raise _Odd("it has no time")
        if self._hub(link.key) is None and self._heir(link.key):  # edits of this key would go astray
            db.execute("DELETE FROM sync_links WHERE account=? AND key=?", (link.account, link.key))
            link.key = self._again(db, link.key)
        got = self._bring(link.key, self._hub(link.key), series, not remote.key, remote.at, had=link.sr)
        self._know(db, link, remote)
        self._agree(link, units(got), units(series))
        link.why, link.tries, link.next_at, link.reread, link.intents = "", 0, 0.0, False, []
        link.before = []
        link.known = self.s.store.rev
        self.s._save(db, link)

    def _agree(self, link: _Link, hub: Units, there: Units) -> set[str]:
        """Sets the shadows after a merge: the parts that are the same agree, the others are to be sent."""
        todo = set()
        sh, sr = dict(link.sh), dict(link.sr)
        for n in _names(hub, there, sh, sr):
            a, b = hub.get(n), there.get(n)
            if a != b and a == sh.get(n) and b == sr.get(n):
                if link.pending:
                    todo.add(n)  # it is still to follow, see _partly
                continue  # else its own way of writing ours
            if a != b:
                todo.add(n)
                sh[n] = _PENDING
            elif a is None:
                sh.pop(n, None)
                sr.pop(n, None)
                continue
            else:
                sh[n] = a
            if b is None:
                sr.pop(n, None)
            else:
                sr[n] = b
        link.sh, link.sr = sh, sr
        return todo

    def _meet(self, key: str, seen: Remote | _Unseen | None) -> _Plan | None:
        """Merges the two sides and saves the outcome here. What is left to do there, if anything."""
        s, a = self.s, self.a
        with s._tx() as db:
            link = s._link(db, "account=? AND key=?", a.key, key)
            hub = self._hub(key)
            if isinstance(seen, Remote):
                assert seen.series
                there = canon(seen.series, self.home)
                if there is None:
                    raise _Odd("it has no time")
                if link and link.state == "aside":
                    link = _Link(a.key, key)
                return self._both(db, link or _Link(a.key, key), hub, seen, there)
            if link and link.state == "live":
                if seen is UNSEEN:
                    if link.lost:  # missing there: first it is to be known whether it was deleted or moved
                        self.report.waits += 1
                        return None
                    remote = link.remote()
                    assert remote.series
                    return self._both(db, link, hub, remote, remote.series)
                return self._lost(db, link, hub)
            if link and link.state == "aside":
                return None
            if hub is None:
                if link and link.state == "new":  # a create that got no answer shows up by itself, see _both
                    # Should it be put back, nothing that was refused before says that it has to wait
                    link.pending, link.why, link.tries, link.next_at = False, "", 0, 0.0
                    s._save(db, link)
                return None
            if link is None:
                if not a.mirror:
                    return None
                link = _Link(a.key, key)
            elif link.state == "gone":
                if not a.mirror:
                    return None
                link.state = "new"
            return self._send(db, link, hub.series, None)

    def _lost(self, db: sqlite3.Connection, link: _Link, hub: _Hub | None) -> _Plan | None:
        """It is gone there."""
        if hub is None:
            self._gone(db, link, missing=True)
            return None
        kept = self._elsewhere(db, link)
        if not kept and self._may_be_elsewhere(db, link):
            return None
        if not kept and self._deleted_there(db, link, hub, self.absent.get(link.remote_id)):
            self._gone(db, link)
            return None
        self._gone(db, link, kept)
        if kept and not self.a.mirror:
            return None
        link.state, link.etag = "new", ""
        return self._send(db, link, hub.series, None)

    def _elsewhere(self, db: sqlite3.Connection, link: _Link) -> bool:
        """Moved to another calendar, or one of two people who were invited has thrown theirs away: not deleted."""
        others = db.execute(
            "SELECT account, linked_at, uid, born FROM sync_links WHERE key=? AND account!=? AND state='live'"
            " AND NOT made",
            (link.key, link.account),
        ).fetchall()
        same = {account for account, *_ in self._siblings(db)}
        if link.moved and link.key in self._exchanged(db):
            return True  # it was we who took it away, see _give_back
        there = "SELECT 1 FROM sync_links WHERE key=? AND account=? AND state='live' AND NOT lost"
        if link.passed and any(db.execute(there, (link.key, account)).fetchone() for account in same):
            return True  # of two in one calendar a person has deleted one
        return any(self._has(db, account, link.remote_id) for account in same) or any(
            bool(uid) and uid == link.uid and (not born or not link.born or born == link.born)
            if account in same  # there it is known for certain
            else at >= self.a.synced_at or not self.a.mirror
            for account, at, uid, born in others
        )

    def _may_be_elsewhere(self, db: sqlite3.Connection, link: _Link) -> bool:
        """A person may have moved it to a calendar that we have not read since. Until then it is not deleted, however
        long that takes, unless that calendar is gone for good."""
        now = self.s.clock()
        if not 0 < link.lost <= now:
            link.lost = now
        others = [(key, at) for key, state, at in self._siblings(db) if state != "closed"]
        if all(at >= link.lost for _, at in others):
            return False
        link.listed = False  # it is asked for again in the next round
        self.report.waits += 1
        self.s._save(db, link)
        db.executemany("UPDATE sync_accounts SET next_at=0 WHERE key=? AND state='ok'", [(key,) for key, _ in others])
        self.s._bell.set()
        return True

    def _deleted_there(self, db: sqlite3.Connection, link: _Link, hub: _Hub, asked: int | None) -> bool:
        """A person has deleted it there: then it goes here too, unless it was changed here since. Or put back here
        since `asked`, the revision of the hub when we asked and heard of that."""
        if asked is not None and self.s.store.back_since("events", link.key, asked):
            return False
        # {}: we asked for it to be deleted, and it has been put back here since
        if self._changed_since(link, hub) or {} in link.intents or self._elsewhere(db, link):
            return False
        self._edit([{"coll": "events", "key": link.key, "delete": True, "base": self.s.store.rev}])
        return True

    def _changed_since(self, link: _Link, hub: _Hub) -> bool:
        """Whether somebody changed it here since both sides were the same. That a date woke up is no change of it."""
        known, now = dict(link.sh), _written_as(hub.series, link.sh, self.home)
        for d, own in now.overrides.items():
            if known.get(n := f"o:{d}") in (None, _PENDING):
                record = self.s.store.record("overrides", f"{link.key}@{d}")
                if record and record.rev <= link.known:
                    known[n] = own
        return changed(now, known)

    def _both(
        self, db: sqlite3.Connection, link: _Link, hub: _Hub | None, remote: Remote, there: Series
    ) -> _Plan | None:
        for like in (link.sr, *link.intents) if link.sr else [units(hub.series)] if hub else []:
            there = _written_as(there, like, self.home)
        there = _as_known(_as_seen(there, remote.unseen, link, self.home), link.sr)
        shown = units(there)
        there = _as_meant(there, remote, link, self.home) if remote.copies else there
        r = units(there)
        for n in [n for n in _names(r, shown) if r.get(n) != shown.get(n) == link.sr.get(n)]:
            link.sr.pop(n, None)  # as it was: what is taken off it now was no more its own then
            if n in r:
                link.sr[n] = r[n]
        late, was = self._late(db, link.key, remote), link.born
        # With an id of its own each time, what was sent with it is found another way, see _key_for
        if (sent_so := self._first_seen(db, link.key, remote)) and not remote.born:
            # It could only arrive when the one that we knew there was gone, by a person's hand or by ours
            if late and hub and link.state == "live" and was and self._deleted_there(db, link, hub, remote.asked):
                hub = None
            if hub or not (late or link.state == "gone"):
                link.state = "new" if link.state == "gone" else link.state
                link.intents, link.made = [i for i in link.intents if not i], True
                link.sh, link.sr = dict(sent_so[0]), dict(sent_so[0])
                link.known = link.sent
        if late and hub is None:
            self._know(db, link, remote)
            link.sh, link.sr, link.intents, link.pending = dict(r), dict(r), [], True
            self.s._save(db, link)
            return _Plan("delete", remote, None)
        if link.state == "new" and link.intents and not link.sr and remote.key:
            # Our create did arrive, and someone may have changed it since. What was sent is where both began. A date it
            # does not have is one that was not sent yet, rather than one taken away.
            sent = max(link.intents, key=lambda i: sum(r.get(n) == v for n, v in i.items()))
            link.sh, link.sr = ({n: v for n, v in sent.items() if n in r} for _ in range(2))
            link.made = True
        before = dict(link.sr)
        whole = self._whole(link, r)
        for n in _names(r, link.sr):  # what we sent without hearing back did arrive
            if n in r and r[n] != link.sr.get(n) and any(r[n] == i.get(n) for i in link.intents):
                link.sh[n] = link.sr[n] = r[n]
            elif n not in r and link.sr.get(n) is not None and any(i and n not in i for i in link.intents):
                link.sh.pop(n, None)
                link.sr.pop(n, None)
        for n, v in whole.items():
            for side in (link.sh, link.sr):
                side[n] = v
                if v is None:
                    del side[n]
        if link.intents and link.sr:
            self._half_arrived(link, before, r, whole)
            self._over(link, remote)
        _went_on(link, before)
        if hub is None:
            # Known to be the event that was deleted here. One that we have not seen before (`new`), or that has another
            # version since a delete of ours that got no answer, may as well be one that a person has put back: then it
            # stays. To delete it once more is a nuisance, to lose it is a loss.
            older = self._older(link.key, remote)
            was_here = self._was_here(link.key) if older else {}
            unseen = link.state == "new" and not remote.untouched
            changed_since = {} in link.intents and link.etag != remote.etag and not self._still_there(db, link)
            unsure = unseen or link.missed or changed_since
            unsure = unsure and not older
            as_it_was = link.state != "gone" and link.sr and not changed(there, link.sr)
            old = older and bool(was_here) and not changed(_written_as(there, was_here, self.home), was_here)
            as_it_was = as_it_was or old
            if as_it_was and not unsure:
                if link.why and link.next_at > self.s.clock() and link.etag == remote.etag:
                    return None  # it was refused; later
                # Read since we asked, now or in a list. Else it is what we knew before that, and says nothing
                read_since = remote.asked is not None or self._still_there(db, link)
                self._know(db, link, remote)
                if older and (not link.sr or changed(there, link.sr)):  # should it be refused, this is what is there
                    link.sh, link.sr = dict(r), dict(r)
                link.pending = True
                asked = {} in link.intents
                self.s._save(db, link)
                if asked and read_since:  # that one did not arrive, and the next may not be sent
                    self._still(link.remote_id, self.s.store.rev)
                return _Plan("delete", remote, None, asked)
            heir = self._heir(link.key)
            if heir and heir == _made_key(f"{link.key} again"):
                known = self.s._link(db, "account=? AND key=?", link.account, heir)
                if known is None or known.state != "live":  # it is that one that was changed here
                    db.execute(
                        "DELETE FROM sync_links WHERE account=? AND key IN (?,?)", (link.account, link.key, heir)
                    )
                    link.key = heir
                    return self._both(db, link, self._hub(heir), remote, there)
            if heir:
                # What was changed there is for the event this has become. That one is made there, and this one goes.
                self._know(db, link, remote)
                if there_now := self._hub(heir):
                    self._merge(link, heir, there_now, remote, there, r)
                link.sh, link.sr, link.pending = dict(r), dict(r), True
                asked = {} in link.intents
                self.s._save(db, link)
                return _Plan("delete", remote, None, asked)
            if as_it_was:
                self.report.kept += 1
            self._import(db, link, remote)
            return None
        if link.state == "gone":
            link.sh, link.sr = {}, {}
        got = self._merge(link, link.key, hub, remote, there, r)
        if link.etag != remote.etag:  # what we sent for the version before is in this one, or can never arrive now
            link.intents = [i for i in link.intents if not i]
        # Our delete may still be done, though nobody wants it any more: of this version, it asked for no other
        late_yet = {} in link.intents and link.etag == remote.etag
        self._know(db, link, remote)
        now = self._read(link.key)
        got = _written_as(got, r, self.home)
        todo = self._agree(link, units(got) | _asleep(now, there, self.home), shown)
        for n in [n for n in todo if r.get(n) != shown.get(n) and units(got).get(n) == r.get(n)]:
            # A date that only goes along with its series there: to be written (`sr` is what it shows until then), but
            # nobody here has said anything of it
            link.sh.pop(n, None)
            if n in r:
                link.sh[n] = r[n]
        _went_on(link, before)
        if not todo:
            waited = not link.pending and link.next_at
            # Not all that it is reported to have is really there: when it never can be, the family is told why
            partly = isinstance(remote.raw, dict) and remote.raw.get("partly")
            why = (self.service.fits(outward(got)) or "") if partly else ""
            link.pending, link.intents, link.why, link.tries = False, [{}] if late_yet else [], why, 0
            link.reread, link.next_at = False, (waited or self.s.clock() + LATE_SECONDS) if late_yet else 0.0
            link.known = self.s.store.rev
            if remote.asked is not None:
                link.before = []
            self.s._save(db, link)
            return None
        return self._send(db, link, got, remote)

    def _whole(self, link: _Link, r: Units) -> Units:
        """What the series itself gets is one request, so is what a date gets, and an Apple event is one file. When a
        part of that is there, the rest was there too: if it is as it was before, somebody has put it back since."""
        had = link.sr
        sent = [i for i in link.intents if i] if had else []
        names = ("title", "location", "notes", *(("when", "rrule") if self.a.service != "outlook" else ()))
        # Another end of a series, or a text taken away, is what somebody else may have done just so
        tells = [n for n in names if n != "rrule" and r.get(n)]
        if same_time(r, had, self.home):  # whoever saves it may name its zone in another way, and we send that as it is
            tells = [n for n in tells if n != "when"]
        series = [i for i in sent if any(r[n] == i.get(n) != had.get(n) for n in tells)]
        dates = [n for n in _names(r) if n.startswith("o:")]
        parts = {n: [i for i in sent if self._partly_there(r[n], i.get(n), had.get(n))] for n in dates}
        if self.a.service in ("apple", "caldav"):
            series = [i for i in sent if i in series or any(i in p for p in parts.values())]
            parts = dict.fromkeys(dates, series)
        out: Units = {}
        for n, ours in (dict.fromkeys(names, series) | parts).items():
            if ours and all(i.get(n) == ours[0].get(n) for i in ours) and had.get(n) != ours[0].get(n) != r.get(n):
                out[n] = ours[0].get(n)
        return out

    @staticmethod
    def _partly_there(now: Any, sent: Any, had: Any) -> bool:
        if not (now and sent) or _PENDING in (now, sent, had) or any((x or {}).get("cancelled") for x in (now, sent)):
            return False
        return any(now[f] == sent.get(f) != (had or {}).get(f) for f in OVERRIDE_FIELDS if now.get(f))

    @staticmethod
    def _half_arrived(link: _Link, before: Units, r: Units, whole: Units) -> None:
        """A series that we changed and whose dates are still to follow. What a date has of its own is said against the
        series, so one that nobody touched can look changed: it is not, when it is all that it was, or was to be."""
        texts = ("title", "when", "location", "notes")
        ours = [u for u in link.intents if u and all(r.get(x) in (before.get(x), u.get(x)) for x in texts)]
        if not ours:
            return  # somebody else has changed the series since
        known = [before, *ours]
        for n in _names(r, link.sr):
            if n in whole:
                continue
            if n.startswith("o:") and r.get(n) != link.sr.get(n) and _on(r, n) in [_on(u, n) for u in known]:
                for side in (link.sh, link.sr):
                    side.pop(n, None)
                    if n in r:
                        side[n] = r[n]

    def _deletes(self, key: str) -> None:
        """Saved when the next request deletes it, as what we send is: should the answer be lost, it was not a person.
        Not before what is read first, or a program that stops there leaves a doubt about something it never asked."""
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
            if link:  # what was seen before that says nothing of this one
                self._dealt_with(db, link.remote_id)
                link.deleting = self.s.clock()
                if {} not in link.intents:
                    link.intents = [*link.intents, {}][-6:]
                self.s._save(db, link)

    def _save_what_is_left(self, key: str, left: Remote) -> None:
        """Our delete took an edit with it that we had not seen: an edit wins, so the event comes in again."""
        there = canon(left.series, self.home) if left.series else None
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
            assert link
            had = link.sr
            if (heir := self._heir(key)) and there and (hub := self._hub(heir)):
                self._merge(link, heir, hub, left, there, units(there))
            self._gone(db, link)
            if heir or there is None or self._hub(key):
                return
            self._bring(key, None, there, not left.key, left.at, had=had)
        self._settle(key, UNSEEN)

    def _not_deleted(self, key: str) -> None:
        """The service said no to it: what is there is news, and not what a delete of ours left."""
        with self.s._tx() as db:
            if link := self.s._link(db, "account=? AND key=?", self.a.key, key):
                link.intents = [i for i in link.intents if i]
                self.s._save(db, link)

    def _partly(self, key: str, series: Series) -> None:
        """This much of our change is there for certain: from now on both sides have had it."""
        sent = units(_must(canon(series, self.home)))
        names = {f"o:{d}" for d in self.service.arrived if d}
        if "" in self.service.arrived:
            names |= {n for n in sent if not n.startswith("o:")}
        with self.s._tx() as db:
            if link := self.s._link(db, "account=? AND key=?", self.a.key, key):
                self._arrived(link, sent, names)
                self.s._save(db, link)

    def _over(self, link: _Link, remote: Remote) -> None:
        """Our last write was cut off, and yet these parts of it arrived: what is different from it now, somebody has
        said after it."""
        dates = {n for u in (*link.intents, link.sr) for n in u if n.startswith("o:")}
        for part in ("", *sorted(dates)) if remote.over else ():
            for sent in link.intents[::-1]:
                if sent and remote.over(outward(from_units(sent)), part[2:], link.raw):
                    self._arrived(link, sent, [part] if part else [n for n in {*sent, *link.sr} if n not in dates])
                    break

    def _arrived(self, link: _Link, sent: Units, names: Collection[str]) -> None:
        if "when" in names:
            # Later a date that is still to follow no longer shows that it only went along with its series here
            last = _agreed(link.sh, link.sr)
            for n in [n for n in _names(sent, last) if n.startswith("o:") and n not in names]:
                own, had = sent.get(n), last.get(n)
                if own and had and own != had and not edits(n[2:], own, had, sent, last, home=self.home):
                    link.sh[n] = own
        was = dict(link.sr)
        for side, n in itertools.product((link.sh, link.sr), names):
            side.pop(n, None)
            if n in sent:
                side[n] = sent[n]
        _went_on(link, was)

    def _not_changed(self, key: str) -> None:
        """Nothing of our last change was done there: that something has a value of it later is a person's doing."""
        with self.s._tx() as db:
            link = self.s._link(db, "account=? AND key=?", self.a.key, key)
            if link and link.intents and link.intents[-1]:
                link.intents = link.intents[:-1]
                self.s._save(db, link)

    def _merge(self, link: _Link, key: str, hub: _Hub, remote: Remote, there: Series, r: Units) -> Series:
        """Merges what is there into the event `key` here. What that became."""
        first, mine = not link.sr, key == link.key
        cancelled = cancelled_there(r, link.sr)
        asked = {n for n in r if n.startswith("o:") and r[n] != link.sr.get(n)}

        def said(unit: str) -> bool:
            # What we sent last and is there is known there, though the rest of it may not have arrived yet
            last = link.intents[-1] if link.intents else {}
            there_too = unit in last and last[unit] == link.sr.get(unit)
            rev = self.s.store.field_rev("events", key, _FIELDS_OF.get(unit, (unit,)))
            known = max(link.known, link.sent) if there_too else link.known
            return mine and rev > known and (unit != "when" or self.s.store.moved_since(key, known))

        def quiet(unit: str) -> bool:
            rev = self.s.store.field_rev("overrides", f"{key}@{unit[2:]}", SYNCED)
            return mine and not first and rev <= link.known

        merged = merge(
            hub.series,
            there,
            link.sh,
            link.sr,
            self._hub_time(key),
            remote.at,
            _asleep(hub, there, self.home),
            said,
            lambda n: n not in link.sr and quiet(n),
            quiet,
            lambda n: self._beneath(link, key, hub, n[2:]) if mine else {},
            self.home,
        )
        want = _must(canon(from_units(merged), self.home))
        want, got = _written_as(want, units(hub.series), self.home), hub.series
        if want != got or (first and not remote.key and self.a.person):
            got = self._bring(key, hub, want, first and not remote.key, remote.at, link, cancelled=cancelled)
        self._edit(self._hidden_hours(key, merged, want, asked), remote.updated, zone_of(merged, self.home))
        # An edit of a date the series has just lost here: "this and all later dates" gave it to another event, and the
        # store knows which, by what they had seen there. Else it is kept, asleep. What we sent without an answer and is
        # there now, they have seen.
        knew = link.known
        if any(i and all(i.get(x) == r.get(x) for x in ("when", "rrule")) for i in link.intents):
            knew = max(knew, link.sent)
        self._edit(
            [
                {"coll": "overrides", "key": f"{link.key}@{n[2:]}", "set": _spoken(merged[n]), "knew": knew}
                for n in sorted(asked)
                if merged.get(n) and not has_date(want, n[2:])
            ],
            remote.updated,
            zone_of(merged, self.home),
            cancelled,
        )
        return got

    def _hidden_hours(self, key: str, merged: Units, want: Series, asked: Collection[str]) -> list[dict[str, Any]]:
        """A person there gave a date the very hours that its series gets from here. Nothing shows of that now, but the
        hours are the date's own, as when somebody here says so: should the series move on, the date stays."""
        out = []
        for n in sorted(asked):
            own = {f: v for f, v in (merged.get(n) or {}).items() if f in PARTS["start"]}
            if own.get("start") and has_date(want, n[2:]) and "start" not in (want.overrides.get(n[2:]) or {}):
                out.append({"coll": "overrides", "key": f"{key}@{n[2:]}", "set": _spoken(own)})
        return out

    def _send(self, db: sqlite3.Connection, link: _Link, series: Series, remote: Remote | None) -> _Plan | None:
        there = canon(remote.series, self.home) if remote and remote.series else None
        series = _written_as(series, units(there), self.home) if there else series
        out = outward(series)
        # A meeting of someone else's: the adapter writes nothing, and says so in words
        locked = remote.raw.get("read_only") if remote and isinstance(remote.raw, dict) else ""
        why = self.service.fits(out) or locked
        if why:
            link.why, link.pending = str(why), False
            self.s._save(db, link)
            return None
        sending, link.sent = units(series), self.s.store.rev
        same = bool(link.intents) and link.intents[-1] == sending
        if not same:
            link.intents = [*link.intents, sending][-6:]
        if remote is None and len(link.intents) > 1 - same:  # asked before: there may come to be two
            self._past(db, _ORPHAN + link.key, link.key, link.intents)
        if link.next_at > self.s.clock() and same:
            self.s._save(db, link)
            return None  # it was refused as it is; later, or when it is changed
        link.pending, link.next_at = True, 0.0
        self.s._save(db, link)
        return _Plan("update" if remote else "create", remote, out, same)

    def _finish(self, token: str | None, rev: int) -> None:
        s, a = self.s, self.a
        with s._tx() as db:
            if not self.again:
                db.execute(  # but for what tells of a delete that has no answer yet
                    "DELETE FROM sync_sights WHERE account=? AND NOT EXISTS (SELECT 1 FROM sync_links k"
                    " WHERE k.account=sync_sights.account AND k.remote_id=sync_sights.remote_id"
                    " AND k.etag=sync_sights.etag AND k.state='live' AND instr(k.intents, '{}'))",
                    (a.key,),
                )
            unfit = db.execute(
                "SELECT why, COUNT(*) FROM sync_links WHERE account=? AND why!='' GROUP BY why ORDER BY 2 DESC",
                (a.key,),
            ).fetchall()
        problem = ""
        n = sum(count for _, count in unfit)
        if n:
            reasons = "; ".join(why.strip().rstrip(".") for why, _ in unfit[:2]) + ("; and more" if unfit[2:] else "")
            problem = f"{n} {'event is' if n == 1 else 'events are'} not up to date there. {reasons}."
        s._say(
            a.key,
            "ok",
            "events" if n else "",
            problem,
            {"n": n} if n else {},
            synced_at=s.clock(),
            token=token,
            hub_rev=rev,
            home=self.home,
            tries=0,
            next_at=s._next_poll(),
            answer="",
            read_at=a.read_at if self.again else self.read_at,
            closed=0,
        )
        with s._tx() as db:  # who waits to hear whether an event was moved here
            waits = "SELECT 1 FROM sync_links k WHERE k.account=? AND k.state='live' AND k.lost>0 AND k.lost<=?"
            others = [] if self.again else self._siblings(db)
            waiting = [x for x, *_ in others if db.execute(waits, (x, self.read_at)).fetchone()]
            db.executemany("UPDATE sync_accounts SET next_at=0 WHERE key=? AND state='ok'", [(x,) for x in waiting])
        if waiting:
            s._bell.set()

    # deletions in bulk

    def _guard(self, live: dict[str, str], gone: set[str], items: dict[str, Remote], keys: Iterable[str]) -> None:
        """More than half of many events deleted at once is more often a mistake than a wish."""
        if len(live) <= GUARD_FROM:
            return
        s, a = self.s, self.a
        there, here = [], []
        by_key = {k: i for i, k in live.items()}
        with s._tx() as db:
            for remote_id in gone:
                hub = self._hub(live[remote_id])
                link = s._link(db, "account=? AND key=?", a.key, live[remote_id])
                if hub and link and not changed(hub.series, link.sh):
                    there.append(live[remote_id])
            for key in keys:
                if key in by_key and by_key[key] not in gone and not self._hub(key) and not self._heir(key):
                    here.append(key)
        side, keys_gone = ("there", there) if len(there) >= len(here) else ("here", here)
        if len(keys_gone) * 2 <= len(live) or a.answer == "accept":
            return
        if a.answer == "restore":
            with s._tx() as db:
                for key in there:  # made again there, from here
                    if link := s._link(db, "account=? AND key=?", a.key, key):
                        self._gone(db, link)  # someone may put the old one back
                        link.state, link.etag, link.pending = "new", "", True
                        s._save(db, link)
                for key in here:
                    if link := s._link(db, "account=? AND key=?", a.key, key):
                        self._import(db, link, items.get(link.remote_id) or link.remote())
            return
        where = f"in the calendar {a.name}" if side == "there" else "here"
        raise _Check(
            f"{len(keys_gone)} of {len(live)} events were deleted {where}. Is that right?",
            f"deleted_{side}",
            {"n": len(keys_gone), "of": len(live)},
        )
