"""A series that is split, runs on again and is split once more, while the calendars and a phone are behind. An edit of
one date goes to the event that had that date when it was seen, wherever it was said, and never to another."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import family_stress as stress

START = {"start": "2027-08-24T17:00", "end": "2027-08-24T18:00", "tz": "Europe/Oslo", "all_day": False}
LAST = "2027-08-27"
SERVICES = ["google", "outlook", "apple"]


class Home:
    def __init__(self, path: Path) -> None:
        self.h = h = stress.House(path, 1, stress.Options({"filters_uid": "1", "rewrites": "reported"}))
        h.trouble, h.quiet, self.n = 0.0, True, 0

    def say(self, key: str, who: str = "wall", coll: str = "events", base: int | None = None, **op: Any) -> dict:
        self.n += 1
        base = self.h.store.rev if base is None else base
        out = self.h.said_here(who, {"id": f"{who}{self.n}", "base": base, "coll": coll, "key": key, **op})
        self.h.now += 60
        return out

    def rest(self) -> None:
        self.h.settle()
        self.h.check()

    def rename(self, where: str, base: int, title: str) -> None:
        """The date LAST of #1, as it is in that calendar now, or as the phone saw it."""
        if where == "phone":
            self.say(f"wall.1@{LAST}", "phone", "overrides", base, set={"title": title})
            return
        p = self.h.people[where]
        e = next(e for e in p.all().values() if e.mark == "#1")
        p.told([e.id], lambda: p.change_date(e, LAST, stress.on_that(e, LAST) | {"title": title}))
        self.h.now += 60

    def titles(self) -> dict[str, str]:
        """Of LAST in each event that has it, everywhere the same."""
        out = {}
        for k in self.h.store.all("events"):
            e = stress.read_hub(self.h.store, k)
            if LAST in e.spans():
                out[e.mark] = (e.dates.get(LAST) or {"title": e.title})["title"]
        return out


SPLIT = {"split": LAST, "to": "wall.2", "set": {"title": "#2 Swim"}}
AGAIN = {"split": LAST, "to": "wall.3", "set": {"title": "#3 Ride"}}
FIRST = {"split": "2027-08-24", "to": "wall.3", "set": {"title": "#3 Ride"}}
LONG, SHORT = {"set": {"rrule": "FREQ=DAILY;COUNT=6"}}, {"set": {"rrule": "FREQ=DAILY;COUNT=3"}}
ONE = {"set": {"start": "2027-03-02T23:00", "end": "2027-03-02T23:30", "rrule": ""}}
OWN = "#1 Race"


@pytest.mark.parametrize("where", [*SERVICES, "phone"])
@pytest.mark.parametrize(
    ("known", "then", "to"),
    [  # what all have seen, what is done here before they hear of it, and which event has the date they mean
        ([], [SPLIT], "#2"),
        ([], [SPLIT, LONG], "#1"),
        ([], [SPLIT, LONG, SHORT], "#2"),
        ([], [SPLIT, LONG, AGAIN], "#2"),
        ([], [SPLIT, FIRST], "#2"),
        ([SPLIT, LONG], [], "#1"),
        ([SPLIT, LONG], [SHORT], ""),
        ([SPLIT, LONG], [ONE], ""),
        ([SPLIT, LONG], [AGAIN], "#3"),
        ([SPLIT, LONG], [AGAIN, LONG, SHORT], "#3"),
        ([SPLIT, LONG], [FIRST], "#3"),
        ([SPLIT, LONG, AGAIN, LONG], [SHORT], ""),
    ],
    ids=lambda x: x if isinstance(x, str) else "+".join(
        next(n for n in ("SPLIT", "AGAIN", "FIRST", "LONG", "SHORT", "ONE") if globals()[n] is y) for y in x
    ) or "nothing",
)  # fmt: skip
def test_an_edit_goes_to_the_event_that_had_the_date(
    tmp_path: Path, where: str, known: Any, then: Any, to: str
) -> None:
    f = Home(tmp_path)
    f.say("wall.1", set={"title": "#1 Run", **START, "rrule": "FREQ=DAILY;COUNT=8"})
    f.rest()
    for op in known:
        f.say("wall.1", **op)
        f.rest()
    base, was = f.h.store.rev, f.titles()
    for op in then:
        f.say("wall.1", **op)
    before = f.titles()
    f.rename(where, base, OWN)
    f.h.settle()
    after = f.titles()
    assert after.keys() == before.keys()
    assert {m for m in after if after[m] != before[m]} == ({to} if to else set()), (was, before, after)
    if to:
        assert after[to] == OWN
    for s, p in f.h.people.items():  # and the same there
        there = {
            e.id: (e.dates.get(LAST) or {"title": e.title})["title"] for e in p.all().values() if LAST in e.spans()
        }
        assert sorted(there.values()) == sorted(after.values()), s


@pytest.mark.parametrize("where", SERVICES)
def test_a_calendar_that_was_linked_after_all_that(tmp_path: Path, where: str) -> None:
    """What it has seen begins with what we made there."""
    f = Home(tmp_path)
    f.say("wall.1", set={"title": "#1 Run", **START, "rrule": "FREQ=DAILY;COUNT=8"})
    f.say("wall.1", **SPLIT)
    f.say("wall.1", **LONG)
    f.rest()
    f.say("wall.1", **SHORT)
    f.rename(where, 0, OWN)
    f.rest()
    assert f.titles() == {"#2": "#2 Swim"}


@pytest.mark.parametrize("where", SERVICES)
@pytest.mark.parametrize(("k", "fault"), itertools.product(range(1, 9), ["after", "crash after", "crash", "503"]))
def test_the_longer_series_arrived_without_an_answer(tmp_path: Path, where: str, k: int, fault: str) -> None:
    """The people of that calendar have seen that the date is there again, or not: we were not told."""
    f = Home(tmp_path)
    f.say("wall.1", set={"title": "#1 Run", **START, "rrule": "FREQ=DAILY;COUNT=8"})
    f.rest()
    f.say("wall.1", **SPLIT)
    f.rest()
    f.say("wall.1", **LONG)
    n = 0

    def plan(_: Any) -> str:
        nonlocal n
        n += 1
        return fault if n >= k else ""

    f.h.ways[where].plan = plan
    f.h.safely(f.h.step, where)
    f.h.ways[where].plan = None
    e = next(e for e in f.h.people[where].all().values() if e.mark == "#1")
    f.say("wall.1", **SHORT)
    if LAST not in e.spans():
        return
    f.rename(where, 0, OWN)
    f.rest()
    assert f.titles() == {"#2": "#2 Swim"}


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("first", SERVICES)
@pytest.mark.parametrize("second", SERVICES)
def test_put_back_in_two_calendars_after_another_took_its_place(
    tmp_path: Path, first: str, second: str, known: bool
) -> None:
    """It went when all its dates became #2. Somebody puts it back in one calendar, and as we make it in the other one,
    somebody puts it back there too: it is one event. `known`: it was already deleted there before that."""
    if first == second:
        return
    f = Home(tmp_path)
    f.say("wall.1", set=START | {"title": "#1 Run", "rrule": "FREQ=DAILY;COUNT=6"})
    f.rest()
    bins = {}
    for s in (first, second):
        p = f.h.people[s]
        e = next(iter(p.all().values()))
        bins[s] = (e.id, p.keep(e))
    f.say("wall.1", split="2027-08-24", to="wall.2", set={"title": "#2 Swim"})
    f.h.step(first)
    if known:
        f.h.step(second)

    def restore(s: str) -> None:
        i, was = bins[s]
        f.h.people[s].told([i], lambda: f.h.people[s].restore(i, was))
        f.h.now += 60

    restore(first)
    f.h.step(first)
    way = f.h.ways[second]
    give, done = way.give, []

    def amid(request: Any) -> Any:
        gone = bins[second][0] not in f.h.people[second].all()
        if request.method in ("POST", "PUT") and "oauth" not in str(request.url) and not done and gone:
            done.append(1)
            restore(second)
        return give(request)

    way.give = amid
    f.h.step(second)
    way.give = give
    assert done
    f.rest()
    for p in f.h.people.values():
        assert sorted(e.mark for e in p.all().values()) == ["#1", "#2"]
    assert len(list(f.h.store.all("events"))) == 2
