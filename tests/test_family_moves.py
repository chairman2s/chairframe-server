"""Two linked calendars of one login, and events that are moved from the one to the other (docs/family.md, Sync): with
the people, the services and the judge of tools/two_calendars.py. A move is never a deletion here. The event stays the
one event it was, with all that anybody says of it later; a calendar that holds all (`mirror`) gets it again, and one
that holds only its own does not."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "tools")]

import family_stress as fs  # noqa: E402
import two_calendars as tc  # noqa: E402

from chairframe.family import outlook, sync  # noqa: E402
from chairframe.family.model import Closed, Denied, NotThere, ServiceDown  # noqa: E402

WAYS = [("outlook", "same id"), ("outlook", "new id"), ("google", "marks"), ("google", "no marks"), ("apple", "")]
WAYS += [("apple", "no stamps")]  # the server does not say when a file was written
MIRRORS = ["11", "10", "01", "00"]


class Two(tc.TwoCalendars):
    def __init__(self, folder: Path, service: str, mirror: str, way: str = "", scoped: bool = False) -> None:
        super().__init__(folder, 4, service, (mirror[0] == "1", mirror[1] == "1"), 0.0)
        self.same_id, self.keeps_marks, self.h.outlook.scoped = way != "new id", way != "no marks", scoped
        self.h.apple.says_when = self.second_dav.says_when = way != "no stamps"

    def make(self, side: Any, rule: str = "") -> None:
        w = {"title": "#1 Lunch", "location": "", "notes": "", "start": "2027-05-04T13:00", "end": "2027-05-04T14:00"}
        self.want["#1"] = w | {"home": side, "rule": rule, "date": {}}
        self.marks = self.h.marks = 1
        if side == "wall":
            return self.wall("wall.1", w | {"tz": fs.HOME, "all_day": False, "rrule": rule})
        with self.at(side) as p:
            p.create(fs.Ev("", w["title"], "", "", w["start"], w["end"], fs.HOME, rule))

    def moved(self, side: int, one: str = "") -> None:
        """`one`: the id of the one that is moved, when there are two."""
        self.h.now += 300
        self.h.outlook.time = self.h.now
        if not self.stands:
            self.begin_moves("#1")
        real = self.find
        self.find = lambda s, mark: [e for e in real(s, mark) if one in ("", e.id)]  # type: ignore[method-assign]
        try:
            self.move("#1", side)
        finally:
            self.find = real  # type: ignore[method-assign]

    def edited(self, side: int, which: int = 0, **fields: str) -> None:
        """`which`: of the two that are there until we have read it, the one we had made or the one moved there."""
        self.h.now += 300
        self.h.outlook.time = self.h.now
        self.want["#1"] |= fields or {"location": "Hall"}
        with self.at(side) as p:
            p.change(list(p.all().values())[which], fields or {"location": "Hall"})

    def step(self, calendar: str) -> None:
        self.h.outlook.time = self.h.now  # its clock does not stand still
        super().step(calendar)

    def good(self) -> None:
        self.rest()
        self.check()


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("mirror", MIRRORS)
@pytest.mark.parametrize("service", ["outlook", "google", "apple"])
def test_an_event_of_the_wall_is_made_in_each_calendar(tmp_path: Path, service: str, mirror: str, scoped: bool) -> None:
    """Of Outlook it is not known whether a transactionId counts in one calendar or in the whole mailbox."""
    t = Two(tmp_path, service, mirror, scoped=scoped)
    t.make("wall")
    t.good()


@pytest.mark.parametrize("mirror", MIRRORS)
@pytest.mark.parametrize(("service", "way"), WAYS)
def test_an_event_is_moved_and_edited_and_moved_back(tmp_path: Path, service: str, way: str, mirror: str) -> None:
    t = Two(tmp_path, service, mirror, way)
    t.make(0)
    t.good()
    t.moved(0)
    t.good()
    t.moved(1)
    t.edited(0)
    t.good()
    t.moved(0)
    t.good()
    t.delete("#1", 1)
    t.good()


@pytest.mark.parametrize("which", [0, -1])
@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("mirror", MIRRORS)
@pytest.mark.parametrize(("service", "way"), WAYS)
def test_an_event_is_edited_where_it_was_moved_to(
    tmp_path: Path, service: str, way: str, mirror: str, first: int, which: int
) -> None:
    t = Two(tmp_path, service, mirror, way)
    t.make(0)
    t.good()
    t.moved(0)
    t.edited(1, which)
    t.step(tc.LINKS[first])
    t.good()


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize(("service", "way"), WAYS)
def test_what_we_had_made_is_moved(tmp_path: Path, service: str, way: str, side: int, first: int) -> None:
    """An event of the wall, and then also our copy of one that a person made there, to where that one is."""
    for made in ("wall", 0):
        t = Two(tmp_path / str(made), service, "11", way)
        t.make(made)
        t.good()
        t.moved(side)
        t.step(tc.LINKS[first])
        t.good()
        t.edited(1 - side)
        t.good()
        t.delete("#1", side)
        t.good()


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize(("service", "way"), WAYS)
def test_an_event_is_moved_and_then_deleted_here(tmp_path: Path, service: str, way: str, first: int) -> None:
    t = Two(tmp_path, service, "11", way)
    t.make(0)
    t.good()
    t.moved(0)
    t.h.now += 300
    t.delete("#1", "wall")
    t.step(tc.LINKS[first])
    t.good()


@pytest.mark.parametrize("service", ["outlook", "google", "apple"])
def test_a_missing_event_is_not_deleted_before_the_other_calendar_was_read(tmp_path: Path, service: str) -> None:
    """Not even when that one does not answer for a while. What nobody can find is deleted then."""
    t = Two(tmp_path, service, "11")
    t.make(0)
    t.good()
    t.moved(0)
    for _ in range(3):
        t.step(tc.LINKS[0])
        assert t.key("#1")
    t.good()
    t.delete("#1", 1)
    t.step(tc.LINKS[1])
    assert t.key("#1")
    t.step(tc.LINKS[0])
    t.step(tc.LINKS[1])
    assert not t.key("#1")
    t.good()


@pytest.mark.parametrize("edits", ["the event", "a date"])
@pytest.mark.parametrize("service", ["outlook", "google", "apple"])
def test_an_event_that_is_missing_is_changed_here(tmp_path: Path, service: str, edits: str) -> None:
    """While the other calendar has yet to be read: the change goes nowhere, and keeps the event, in both calendars."""
    t = Two(tmp_path, service, "11")
    t.make("wall", "FREQ=WEEKLY;COUNT=9")
    t.good()
    t.h.now += 300
    with t.at(0) as p:
        p.remove(next(iter(p.all().values())))
    t.step(tc.LINKS[0])
    t.h.now += 300
    if edits == "the event":
        t.wall("wall.1", {"location": "Hall"})
    else:
        t.wall("wall.1@2027-05-11", {"location": "Hall"}, "overrides")
    for c in (0, 0, 1, 0, 1):
        t.step(tc.LINKS[c])
    for i in (0, 1):
        with t.at(i) as p:
            (e,) = p.all().values()
            assert (e.location if edits == "the event" else e.dates["2027-05-11"]["location"]) == "Hall", i


@pytest.mark.parametrize("service", ["outlook", "google", "apple"])
def test_what_only_we_have_is_changed_of_a_missing_event(tmp_path: Path, service: str) -> None:
    """Nothing is to be written there for it. That does not make the event one that is there after all: it was deleted,
    and that is not forgotten."""
    t = Two(tmp_path, service, "11")
    t.make(0)
    t.good()
    t.delete("#1", 0)
    t.step(tc.LINKS[0])
    t.wall(t.key("#1"), {"reminders": [30]})
    t.step(tc.LINKS[0])
    t.rest()
    assert not t.h.store.all("events")
    assert not any(t.find(i, "#1") for i in (0, 1))


@pytest.mark.parametrize("service", ["outlook", "google", "apple"])
def test_what_waits_for_the_other_calendar_is_no_peace(tmp_path: Path, service: str) -> None:
    t = Two(tmp_path, service, "11")
    t.make(0)
    t.good()
    t.delete("#1", 0)
    t.h.now += 300
    first, other = (t.accounts[c] for c in tc.LINKS)
    t.h.outlook.time = t.h.now
    report = t.h.sync.step(first)
    assert (report.writes, report.hub, report.quiet) == (0, 0, False)
    t.h.now += 60
    t.h.sync.step(other)
    assert t.h.sync.step(first).hub == 1


@pytest.mark.parametrize("nth", [0, 1])
@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("mirror", ["11", "01"])
@pytest.mark.parametrize("service", ["google", "apple"])
def test_one_of_two_in_a_calendar_is_deleted_before_we_read_the_move(
    tmp_path: Path, service: str, mirror: str, first: int, nth: int
) -> None:
    """Whichever of the two: the event stays. Of Outlook it cannot be known (docs/family-outlook.md)."""
    t = Two(tmp_path, service, mirror)
    t.make(0)
    t.good()
    t.moved(0)
    with t.at(1) as p:
        two = list(p.all().values())
        assert len(two) == 2
        p.remove(two[nth])
    t.step(tc.LINKS[first])
    t.rest()
    assert len(t.h.store.all("events")) == 1
    with t.at(1) as p:
        assert len(p.all()) == 1
    # And it is no reason to keep an event that somebody deletes after that
    t.h.now += 300
    with t.at(1) as p:
        p.remove(next(iter(p.all().values())))
    t.rest()
    assert not t.h.store.all("events")


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("service", ["google", "apple"])
def test_both_of_two_in_a_calendar_are_deleted(tmp_path: Path, service: str, first: int) -> None:
    t = Two(tmp_path, service, "11")
    t.make(0)
    t.good()
    t.moved(0)
    with t.at(1) as p:
        for e in list(p.all().values()):
            p.remove(e)
    t.step(tc.LINKS[first])
    t.rest()
    assert not t.h.store.all("events")


OUTAGES = {  # what the other calendar answers, and whether a missing event waits for it
    "no answer": (ServiceDown("no answer"), True),
    "log in again": (Denied("log in"), True),
    "gone for good": (Closed("no such calendar"), False),
    "unknown each time": (NotThere("no such calendar"), False),
}


@pytest.mark.parametrize("moved", [True, False])
@pytest.mark.parametrize("why", OUTAGES)
@pytest.mark.parametrize("service", ["outlook", "google", "apple"])
def test_a_missing_event_waits_for_the_other_calendar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, service: str, why: str, moved: bool
) -> None:
    """However long that takes, with what only we have of it. Unless there is no such calendar any more."""
    t = Two(tmp_path, service, "11")
    t.make(0)
    t.good()
    key = t.key("#1")
    t.wall(key, {"reminders": [30], "countdown": True})
    t.good()
    other, (error, waits) = t.accounts["cal-2"], OUTAGES[why]
    real = sync._Run.go

    def go(run: Any) -> None:
        if run.a.key == other:
            raise error
        real(run)

    t.moved(0) if moved else t.delete("#1", 0)
    with monkeypatch.context() as m:
        m.setattr(sync._Run, "go", go)
        for _ in range(8):
            t.h.now += 3 * 3600
            t.step("cal-2")
            t.step("c")
        assert bool(t.h.store.all("events")) is waits
        t.h.now += 30 * 86_400
        t.step("c")
        assert bool(t.h.store.all("events")) is waits
    t.h.sync.logged_in(t.h.sync.account(other).login)
    t.rest()
    if moved:
        now = t.h.store.get("events", t.key("#1"))
        assert t.key("#1") == key and now["reminders"] == [30] and now["countdown"]
    else:
        assert not t.h.store.all("events")


def test_an_unlinked_calendar_is_not_waited_for(tmp_path: Path) -> None:
    t = Two(tmp_path, "apple", "11")
    t.make(0)
    t.good()
    t.delete("#1", 0)
    t.step("c")
    assert t.key("#1")
    t.h.sync.remove_account(t.accounts["cal-2"])
    t.step("c")
    assert not t.h.store.all("events")


def test_the_other_calendar_is_read_at_once_when_an_event_is_missing(tmp_path: Path) -> None:
    t = Two(tmp_path, "apple", "11")
    t.make(0)
    t.good()
    t.delete("#1", 0)

    def due() -> list[str]:
        return [a.calendar for a in t.h.sync.linked() if a.next_at <= t.h.now - 30]

    t.step("c")
    assert due() == ["cal-2"]
    t.step("cal-2")
    assert due() == ["c"]
    t.step("c")
    assert not t.key("#1")


class OldOutlook:
    """The transactionId and the names as they were before they told calendars apart."""

    def __init__(self, m: pytest.MonkeyPatch) -> None:
        real = uuid.uuid5
        m.setattr(outlook.uuid, "uuid5", lambda space, text: real(space, " ".join(text.split()[:2])))
        m.setattr(sync._Run, "_name", lambda self, key: key)


def test_outlook_gives_us_the_event_of_another_calendar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    OldOutlook(monkeypatch)
    t = Two(tmp_path, "outlook", "11")
    t.make("wall")
    t.good()


def test_two_calendars_were_linked_to_one_event_of_outlook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """By an older version. It is not missing in the second one because somebody deleted it."""
    t = Two(tmp_path, "outlook", "11")
    with monkeypatch.context() as m:
        OldOutlook(m)
        m.setattr(sync._Run, "_has", lambda *_: False)
        t.make("wall")
        for c in tc.LINKS:
            t.h.sync.step(t.accounts[c])  # both in the same second of Outlook
    with t.h.sync._tx() as db:
        ((one,), (two,)) = db.execute("SELECT remote_id FROM sync_links").fetchall()
    assert one == two
    t.good()


@pytest.mark.parametrize("arrives", [0, 2, 20])
@pytest.mark.parametrize("calendar", tc.LINKS)
def test_a_create_of_an_older_version_arrives_late(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calendar: str, arrives: int
) -> None:
    """It was asked for with the old transactionId, and had no answer when the server was updated."""
    t, late = Two(tmp_path, "outlook", "11"), []
    give: Callable[[httpx.Request], httpx.Response] = t.way.handle_request

    def swallow(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and "events" in request.url.path:
            request.read()
            late.append(request)
            raise fs.Crash
        return give(request)

    with monkeypatch.context() as m:
        OldOutlook(m)
        m.setattr(t.way, "handle_request", swallow)
        t.make("wall")
        t.step(calendar)
    assert late
    for _ in range(arrives):
        for c in tc.LINKS:
            t.step(c)
    t.way.inner.handle_request(late[0])
    t.good()


@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize(("service", "way"), WAYS[:-1])
def test_an_event_is_back_in_the_calendar_that_holds_all(
    tmp_path: Path, service: str, way: str, first: int, edited: bool
) -> None:
    """Our copy was moved from there to where the event itself was, and then the event itself the other way. The one
    that is left in the first calendar goes. In the other order it is there that the event is to be."""
    for side in (0, 1):
        t = Two(tmp_path / str(side), service, "10", way)
        t.make(1)
        t.good()
        ids = [next(iter(t.find(x, "#1"))).id for x in (0, 1)]
        for x in (side, 1 - side):
            t.moved(x, ids[x])
            if way == "new id":
                ids[x] = list(t.h.outlook.events)[-1]
            if edited:
                t.edited(1 - x, [e.id for e in t.find(1 - x, "#1")].index(ids[x]), notes=f"Cake {x}")
        t.step(tc.LINKS[first])
        t.good()


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("side", [0, 1])
def test_nobody_knows_what_was_moved_last(tmp_path: Path, side: int, first: int) -> None:
    """As above, and the server does not say when a file was written: the event stays in both."""
    t = Two(tmp_path, "apple", "10", "no stamps")
    t.make(1)
    t.good()
    ids = [next(iter(t.find(x, "#1"))).id for x in (0, 1)]
    for x in (side, 1 - side):
        t.moved(x, ids[x])
    t.step(tc.LINKS[first])
    t.rest()
    assert [len(t.find(x, "#1")) for x in (0, 1)] == [1, 1]
    here = [fs.read_hub(t.h.store, k) for k in t.h.store.all("events")]
    assert [e.title for e in here if e] == ["#1 Lunch"]


@pytest.mark.parametrize("seed", range(1, 13))
def test_a_household_that_moves_its_events(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody moves an event there and back in the same second: what was done last is all that can be known."""
    move = tc.TwoCalendars.move

    def later(self: tc.TwoCalendars, mark: str, side: int) -> None:
        self.h.now += 3
        move(self, mark, side)

    monkeypatch.setattr(tc.TwoCalendars, "move", later)
    assert not tc.run(seed, 60)["wrong"]


@pytest.mark.parametrize("first", [0, 1])
def test_what_we_put_right_is_no_later_move(tmp_path: Path, first: int) -> None:
    """A series is moved to another time in Google and leaves a date behind, which we put right as we read it. That was
    not what was done last: our copy has come to the calendar that holds only its own since, and is the event now."""
    t = Two(tmp_path, "google", "01", "marks")
    t.h.google.rewrites = "kept"
    t.make(0, "FREQ=WEEKLY;COUNT=9")
    t.good()
    t.wall(f"{t.key('#1')}@2027-05-11", {"title": "#1 Its"}, "overrides")
    t.rest()
    ids = [next(iter(t.find(x, "#1"))).id for x in (0, 1)]
    for x in (0, 1):
        t.moved(x, ids[x])
        if not x:
            with t.at(1) as p:
                e = next(e for e in p.all().values() if e.id == ids[0])
                p.change(e, {"start": "2027-05-04T15:00", "end": "2027-05-04T16:00", "tz": e.tz, "rule": e.rule})
    t.step(tc.LINKS[first])
    t.rest()
    assert [len(t.find(x, "#1")) for x in (0, 1)] == [1, 1]


@pytest.mark.parametrize(("service", "way"), WAYS)
def test_an_event_that_has_moved_before_goes_and_comes_between_two_looks(
    tmp_path: Path, service: str, way: str
) -> None:
    """In Outlook it may have another id then. What it was in the other calendar long ago does not count."""
    t = Two(tmp_path, service, "00", way)
    t.make(1)
    t.good()
    t.moved(1)
    t.good()
    t.wall(t.key("#1"), {"start": "2027-05-04T17:00", "end": "2027-05-04T18:00"})
    t.want["#1"] |= {"start": "2027-05-04T17:00", "end": "2027-05-04T18:00"}
    t.good()
    t.moved(0)
    t.edited(1, start="2027-05-04T13:00", end="2027-05-04T14:00", tz=fs.HOME, rule="")
    for n in ("tz", "rule"):
        t.want["#1"].pop(n) if n == "tz" else None
    t.moved(1)
    t.good()
