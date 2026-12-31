"""A write of ours that gets no answer, and a second one right after it that fails in another way. Only the attempt that
was not done for certain may be forgotten: the one before may have been done all the same. Meanwhile people go on."""

from __future__ import annotations

import copy
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import family_stress as stress
from test_family_stress import say

AT = {"start": "2027-05-04T17:00", "end": "2027-05-04T18:00", "tz": "Europe/Oslo", "all_day": False}
ONE = {"title": "#1 Dinner", **AT}
SERIES = ONE | {"rrule": "FREQ=WEEKLY;COUNT=6"}
FIRST = ("after", "late")
SECOND = ("before", "503", "crash after")


class Case:
    """One event, and a write of it to one service that goes wrong twice."""

    def __init__(self, service: str, series: bool) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.h = h = stress.House(Path(self.dir.name), 1, stress.Options({"filters_uid": "1", "rewrites": "reported"}))
        h.trouble, h.quiet, self.service, self.n = 0.0, True, service, 0
        self.p, self.way = h.people[service], h.ways[service]
        self.fields = SERIES if series else ONE

    def say(self, **op: Any) -> None:
        self.n += 1
        say(self.h, f"c{self.n}", "wall.1", **op)
        self.h.now += 60

    def write(self, at: int, first: str, gap: int, second: str) -> int:
        """One round in which these requests go wrong. How many there were."""
        n = 0

        def plan(_: httpx.Request) -> str:
            nonlocal n
            n += 1
            return {at: first, at + gap: second}.get(n, "")

        self.way.plan = plan
        self.h.safely(self.h.step, self.service)
        self.way.plan = None
        self.h.now += 60
        return n

    @property
    def there(self) -> Any:
        return next((e for e in self.p.all().values() if e.mark == "#1"), None)

    def was(self) -> Any:
        """What a person would find in the bin."""
        e, h = self.there, self.h
        if self.service == "google":
            all_ = h.google.calendars["primary"].events.values()
            return e.id, (e.mark, [copy.deepcopy(x) for x in all_ if e.id in (x["id"], x.get("recurringEventId"))])
        return e.id, ((e.mark,) if self.service == "outlook" else (e.mark, h.apple.events()[e.id][1]))

    def restore(self, i: str, was: Any) -> None:
        self.p.told([i], lambda: self.p.restore(i, was))
        self.h.now += 60

    def edit(self, title: str) -> None:
        e = self.there
        self.p.told([e.id], lambda: self.p.change(e, {"title": title}))
        self.h.now += 60

    def remove(self) -> None:
        e = self.there
        self.p.told([e.id], lambda: self.p.remove(e))
        self.h.now += 60

    def titles(self) -> list[list[str]]:
        """Here, and in each calendar."""
        h = self.h
        here = [stress.read_hub(h.store, k).title for k in h.store.all("events")]
        return [here, *([e.title for e in p.all().values()] for p in h.people.values())]

    def close(self) -> None:
        self.h.store.close()
        self.dir.cleanup()


def twice(service: str, series: bool, first: str, begin: Any) -> Iterator[tuple[Case, str]]:
    """Each place and each way in which the second attempt can fail."""
    for second in SECOND:
        for gap in (1, 2):
            for at in range(1, 30):
                case = Case(service, series)
                begin(case)
                case.was_there = case.there and case.was()  # type: ignore[attr-defined]
                if case.write(at, first, gap, second) < at:
                    case.close()
                    break
                yield case, f"{first} at {at}, {second} {gap} later"
                case.close()


def live(c: Case) -> None:
    c.say(set=c.fields)
    c.h.settle()


def deleted(c: Case) -> None:
    live(c)
    c.say(delete=True)


def renamed(c: Case) -> None:
    live(c)
    c.say(set={"title": "#1 Supper", "location": "Hall"})


SERVICES = ["google", "outlook", "apple"]
each = pytest.mark.parametrize(
    ("service", "series", "first"), [(s, x, f) for s in SERVICES for x in (False, True) for f in FIRST]
)
one = pytest.mark.parametrize(("service", "series", "first"), [(s, False, f) for s in SERVICES for f in FIRST])


@each
@pytest.mark.parametrize("read", [False, True])
def test_put_back_after_our_delete(service: str, series: bool, first: str, read: bool) -> None:
    """`read`: a whole round of this calendar before a person puts it back."""
    done = 0
    for c, how in twice(service, series, first, deleted):
        c.way.arrive(all_=True)
        if read:
            c.h.step(service)
            c.h.now += 60
        if c.there:
            continue
        done += 1
        c.restore(*c.was_there)
        c.h.settle()
        assert c.titles() == [["#1 Dinner"]] * 4, how
        c.h.check()
    assert done


@pytest.mark.parametrize("series", [False, True])
@pytest.mark.parametrize("service", SERVICES)
def test_put_back_just_before_our_second_delete(service: str, series: bool) -> None:
    """The first one, without an answer, arrives when we have read once more, a person puts the event back, and then the
    second is refused for what it finds. That says nothing of the first: it was done."""
    c = Case(service, series)
    deleted(c)
    there, waiting = c.was(), []

    def plan(request: httpx.Request) -> str:
        if request.method != "DELETE":
            return ""
        if not waiting or c.h.now < again:
            waiting.append(request)
            return "before"
        if len(waiting) < 9:
            c.way.give(waiting[0])
            assert not c.there
            c.restore(*there)
            waiting.extend([request] * 9)
        return ""

    c.way.plan, again = plan, c.h.now + 50
    c.h.safely(c.h.step, service)
    assert waiting and c.there
    c.h.now = again + 50
    c.h.safely(c.h.step, service)
    c.way.plan = None
    assert len(waiting) > 9 and c.there
    c.h.now += 60
    c.h.settle()
    assert c.titles() == [["#1 Dinner"]] * 4
    c.h.check()
    c.close()


@one
@pytest.mark.parametrize("then", ["edit", "remove", "put back here", "remove and restore"])
def test_a_person_goes_on_after_our_delete(service: str, series: bool, first: str, then: str) -> None:
    for c, how in twice(service, series, first, deleted):
        if then == "put back here":
            c.say(set=c.fields)
        elif not c.there:
            continue
        elif then == "edit":
            c.edit("#1 Lunch")
        else:
            i, was = c.was()
            c.remove()
            if then == "remove and restore":
                c.h.step(service)
                c.restore(i, was)
        c.h.settle()
        titles = c.titles()
        if then != "remove and restore":  # there nobody can know in each case: only that all are the same
            due = {"edit": ["#1 Lunch"], "remove": [], "put back here": ["#1 Dinner"]}[then]
            assert titles == [due] * 4, how
        c.h.check()


@one
@pytest.mark.parametrize("then", ["nothing", "edit", "remove and restore", "delete here"])
def test_a_person_goes_on_after_our_create(service: str, series: bool, first: str, then: str) -> None:
    for c, how in twice(service, series, first, lambda c: c.say(set=c.fields)):
        due: list[str] | None = ["#1 Dinner"]
        if then == "delete here":
            c.say(delete=True)
            due = None  # it can come in once more: nobody knows whether a person put it back
        elif then != "nothing":
            if not c.there:
                continue
            if then == "edit":
                c.edit("#1 Lunch")
                due = ["#1 Lunch"]
            else:
                i, was = c.was()
                c.remove()
                c.restore(i, was)
        c.h.settle()
        if due is not None:
            assert c.titles() == [due] * 4, how
        c.h.check()


@one
@pytest.mark.parametrize("then", ["nothing", "edit", "remove", "delete here"])
def test_a_person_goes_on_after_our_change(service: str, series: bool, first: str, then: str) -> None:
    for c, how in twice(service, series, first, renamed):
        due: list[str] | None = ["#1 Supper"]
        if then == "edit":
            e = c.there
            c.p.told([e.id], lambda c=c, e=e: c.p.change(e, {"notes": "Bring it"}))
            c.h.now += 60
        elif then == "remove":
            c.remove()
            due = None  # whether they knew the new name, the check tells
        elif then == "delete here":
            c.say(delete=True)
            due = []
        c.h.settle()
        if due is not None:
            assert c.titles() == [due] * 4, how
        if then == "edit":
            assert {e.notes.strip() for p in c.h.people.values() for e in p.all().values()} == {"Bring it"}, how
        c.h.check()


@one
@pytest.mark.parametrize("rounds", [1, 2])
def test_a_late_delete_of_ours_comes_after_the_event_was_put_back_here(
    service: str, series: bool, first: str, rounds: int
) -> None:
    """The next reading still finds it there, and here it is wanted again. That it is gone then is our own doing."""
    c = Case(service, series)
    c.say(set=c.fields)
    c.h.settle()
    held: list[httpx.Request] = []
    c.say(delete=True)

    def plan(request: httpx.Request) -> str:
        if held or request.method != "DELETE":
            return "503" if held else ""
        held.append(request)
        raise httpx.ReadTimeout("no answer", request=request)

    c.way.plan = plan
    c.h.safely(c.h.step, service)
    c.way.plan = None
    assert held
    c.h.now += 60
    c.say(set={"title": c.fields["title"]})
    for _ in range(rounds):
        c.h.safely(c.h.step, service)
        c.h.now += 120
    if first == "late":
        c.way.give(held[0])
        c.h.step(service)
        c.h.settle()
        assert c.titles() == [["#1 Dinner"]] * 4
    else:  # it never came, and much later somebody does delete it
        c.h.now += 3600
        c.h.step(service)
        c.remove()
        c.h.settle()
        assert c.titles() == [[]] * 4
    c.close()


@pytest.mark.parametrize("more", [False, True])
@pytest.mark.parametrize("back", ["title", "location", "notes"])
@pytest.mark.parametrize("series", [False, True])
@pytest.mark.parametrize("service", ["google", "outlook", "apple"])
def test_one_part_of_our_unheard_change_is_put_back(service: str, series: bool, back: str, more: bool) -> None:
    """The rest of it is there, so that part was there too: that it is as before is what somebody said after that.
    `more`: the wall has gone on as well."""
    c = Case(service, series)
    old = {"title": "#1 Dinner", "location": "Home", "notes": "Old"}
    c.say(set={**c.fields, **old})
    c.h.settle()
    c.say(set={"title": "#1 Ours", "location": "Out", "notes": "New"})
    lost = ["after"]
    c.way.plan = lambda r: lost.pop() if lost and r.method in ("PUT", "PATCH") else ""
    c.h.safely(c.h.step, service)
    c.way.plan = None
    c.h.now += 60
    assert c.there.title == "#1 Ours"
    e = c.there
    c.p.told([e.id], lambda: c.p.change(e, {back: old[back]}))
    c.h.now += 60
    if more:
        c.say(set={"start": "2027-05-04T19:00", "end": "2027-05-04T20:00"})
    c.h.settle()
    c.h.check()
    want = {"title": "#1 Ours", "location": "Out", "notes": "New", back: old[back]}
    assert {f: getattr(c.there, f).strip() for f in want} == want


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("more", [False, True])
@pytest.mark.parametrize("back", ["title", "location", "notes", "start"])
@pytest.mark.parametrize("service", ["google", "outlook", "apple"])
def test_one_part_of_our_unheard_change_of_a_date_is_put_back(service: str, back: str, more: bool, own: bool) -> None:
    """As above, for one date. `own`: it had these of its own before."""
    c = Case(service, True)
    day = "2027-05-11"
    old = {"title": "#1 Dinner", "location": "Home", "notes": "Old"}
    c.say(set={**c.fields, **old})
    at = {"start": f"{day}T17:00", "end": f"{day}T18:00"}
    if own:
        old, at = {"title": "#1 Its", "location": "", "notes": "Its"}, {"start": f"{day}T07:00", "end": f"{day}T08:00"}
        say(c.h, "d1", f"wall.1@{day}", coll="overrides", set={**old, **at})
    c.h.settle()
    ours = {"title": "#1 Ours", "location": "Out", "notes": "New", "start": f"{day}T09:00", "end": f"{day}T10:00"}
    c.h.now += 60
    say(c.h, "d2", f"wall.1@{day}", coll="overrides", set=ours)
    c.h.now += 60
    lost = ["after"]
    c.way.plan = lambda r: lost.pop() if lost and r.method in ("PUT", "PATCH") else ""
    c.h.safely(c.h.step, service)
    c.way.plan = None
    c.h.now += 60
    assert (c.there.dates[day] or {})["title"] == "#1 Ours"
    e = c.there
    was = at if back == "start" else {back: old[back]}
    c.p.told([e.id], lambda: c.p.change_date(e, day, stress.on_that(e, day) | (e.dates[day] or {}) | was))
    c.h.now += 60
    if more:
        c.say(set={"title": "#1 Series"})
    c.h.settle()
    c.h.check()
    want = ours | was
    if more and back == "title" and not own:
        want["title"] = "#1 Series"  # it is as in its series
    got = stress.on_that(c.there, day) | (c.there.dates.get(day) or {})
    assert {f: got[f].strip() for f in want} == want


def test_a_whole_date_of_our_unheard_file_is_put_back(tmp_path: Path) -> None:
    """An event is one file for Apple: the new name of the series is there, so what its date got was there as well."""
    c, day = Case("apple", True), "2027-05-11"
    c.say(set=c.fields)
    say(c.h, "d1", f"wall.1@{day}", coll="overrides", set={"title": "#1 Its"})
    c.h.settle()
    c.h.now += 60
    say(c.h, "d2", f"wall.1@{day}", coll="overrides", set={"title": "#1 New"})
    c.say(set={"title": "#1 Series"})
    lost = ["after"]
    c.way.plan = lambda r: lost.pop() if lost and r.method == "PUT" else ""
    c.h.safely(c.h.step, "apple")
    c.way.plan = None
    c.h.now += 60
    e = c.there
    assert (e.dates[day] or {})["title"] == "#1 New"
    c.p.told([e.id], lambda: c.p.change_date(e, day, (e.dates[day] or {}) | {"title": "#1 Its"}))
    c.h.now += 60
    c.h.settle()
    c.h.check()
    assert c.there.title == "#1 Series" and (c.there.dates[day] or {})["title"] == "#1 Its"


@pytest.mark.parametrize("service", ["google", "outlook", "apple"])
def test_a_person_ends_a_series_as_our_lost_change_would_have(service: str) -> None:
    """Our change never came there. That a person does one thing of it too does not mean that they undid the others."""
    c = Case(service, True)
    c.say(set=c.fields)
    c.h.settle()
    c.say(set={"title": "#1 Ours", "rrule": "FREQ=WEEKLY;COUNT=3"})
    lost = ["before"]
    c.way.plan = lambda r: lost.pop() if lost and r.method in ("PUT", "PATCH") else ""
    c.h.safely(c.h.step, service)
    c.way.plan = lambda r: "503" if r.method in ("PUT", "PATCH") else ""
    c.h.now += 60
    e = c.there
    if e.title == "#1 Ours":
        pytest.skip("it was sent once more")
    at = {"start": e.start, "end": e.end, "tz": e.tz, "rule": e.rule.replace("6", "3")}
    c.p.told([e.id], lambda: c.p.change(e, at))
    c.way.plan = None
    c.h.settle()
    assert c.there.title == "#1 Ours"
