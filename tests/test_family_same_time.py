"""The same time written in another way is nobody's change, in any service (docs/family.md, Sync: `same_time`): it does
not beat a move, it keeps nothing that somebody deletes, and no service refuses it for the name. And a calendar that is
linked again finds each event again, also where somebody has made a copy of it."""

from __future__ import annotations

from itertools import permutations
from pathlib import Path
from typing import Any

import pytest
from test_family_between import Home, fs

HERE = {"title": "#1 Dinner", "location": "", "notes": "", "all_day": False}
NEW_YORK = HERE | {"start": "2027-10-17T20:00", "end": "2027-10-17T20:30", "tz": "America/New_York"}
IN_OSLO = {"start": "2027-10-18T02:00", "end": "2027-10-18T02:30", "tz": "Europe/Oslo"}  # the same moments
MOVED = {"start": "2027-10-20T09:00", "end": "2027-10-20T09:15"}


class Some(Home):
    """With some of the services only, and more than one event."""

    def __init__(self, folder: Path, services: tuple[str, ...]) -> None:
        fixed = {"filters_uid": "1", "if_match": "1", "rewrites": "reported", "stamps": "later"}
        self.house = fs.House(folder, 1, fs.Options(fixed, services=services))
        self.house.trouble, self.house.quiet, self.n = 0.0, True, 0

    def event(self, who: str) -> Any:
        return next(e for e in self.house.people[who].all().values() if e.mark == "#1")

    def rest(self) -> Any:
        self.house.settle()
        self.house.check()
        return next(e for e in self.here() if e.mark == "#1")

    def here(self) -> list[Any]:
        store = self.house.store
        return [e for k in store.all("events") if (e := fs.read_hub(store, k))]


def home(tmp_path: Path, services: tuple[str, ...], event: dict[str, Any]) -> Some:
    h = Some(tmp_path, services)
    h.say("events", "wall.1", set=event)
    h.rest()
    h.house.now += 600
    return h


def saved(h: Some, who: str, name: str) -> None:
    """An app writes the event as it is, with another name for its zone."""
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.again(e, None, "", name))
    h.house.now += 600


@pytest.mark.parametrize("order", ["the move first", "the zone first"])
@pytest.mark.parametrize("reads", [0, 1], ids=["the move is read first", "the zone is read first"])
@pytest.mark.parametrize(("one", "other"), [*permutations(("google", "outlook", "apple"), 2), ("apple", "the wall")])
def test_another_zone_does_not_beat_a_move(tmp_path: Path, one: str, other: str, reads: int, order: str) -> None:
    both = (one, other) if other != "the wall" else (one, "google")
    h = home(tmp_path, both, NEW_YORK)

    def zone() -> None:
        if other == "the wall":
            h.say("events", "wall.1", set=IN_OSLO | {"all_day": False})
        else:
            h.change(other, IN_OSLO | {"rule": ""})
        h.house.now += 600

    if order == "the zone first":
        zone()
    h.change(one, MOVED | {"tz": h.event(one).tz, "rule": ""})
    h.house.now += 600
    if order == "the move first":
        zone()
    h.house.step(both[reads])
    e = h.rest()
    assert (fs.convert(e.start, e.tz, "America/New_York"), e.tz) == (MOVED["start"], "America/New_York")


@pytest.mark.parametrize("away", [False, True], ids=["another zone", "moved"])
@pytest.mark.parametrize("read", [False, True], ids=["both at once", "one by one"])
@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_another_zone_here_and_back_again_does_not_beat_a_move(
    tmp_path: Path, who: str, read: bool, away: bool
) -> None:
    """Here the event is as it was when both were the same. Only who had moved it in between has put it back."""
    h = home(tmp_path, (who,), HERE | IN_OSLO)
    there = {k: NEW_YORK[k] for k in ("start", "end", "tz", "all_day")}
    h.say("events", "wall.1", set=there | ({"end": "2027-10-17T21:00"} if away else {}))
    h.house.now += 600
    if read and not away:
        h.house.step(who)
    h.change(who, MOVED | {"tz": IN_OSLO["tz"], "rule": ""})
    h.house.now += 600
    h.say("events", "wall.1", set=IN_OSLO | {"all_day": False})
    h.house.now += 600
    assert h.rest().start == (IN_OSLO if away else MOVED)["start"]


@pytest.mark.parametrize("rule", ["", "FREQ=WEEKLY;BYDAY=MO,TU,SU", "FREQ=MONTHLY;COUNT=5"])
@pytest.mark.parametrize("who", ["google", "apple"])
def test_another_name_of_its_zone_does_not_undo_a_new_rule(tmp_path: Path, who: str, rule: str) -> None:
    h = home(tmp_path, (who, "outlook"), NEW_YORK | {"rrule": "FREQ=MONTHLY;BYDAY=3SU;COUNT=9"})
    new = {"start": "2027-08-08T12:00", "end": "2027-08-08T13:00"}
    h.say("events", "wall.1", set={**new, "tz": "America/New_York", "all_day": False, "rrule": rule})
    h.house.now += 600
    saved(h, who, "US/Eastern")
    e = h.rest()
    assert (e.start, e.rule) == (new["start"], rule)


@pytest.mark.parametrize("rule", ["", "FREQ=WEEKLY;COUNT=9"])
@pytest.mark.parametrize(("tz", "name"), [("Asia/Tokyo", "Japan"), ("America/New_York", "US/Eastern")])
@pytest.mark.parametrize("first", ["the delete", "the zone"])
def test_another_name_of_its_zone_does_not_bring_an_event_back(
    tmp_path: Path, tz: str, name: str, rule: str, first: str
) -> None:
    h = home(tmp_path, ("google", "apple"), NEW_YORK | {"tz": tz, "rrule": rule})
    if first == "the zone":
        saved(h, "apple", name)
        h.house.step("apple")
    p, e = h.house.people["google"], h.event("google")
    p.told([e.id], lambda: p.remove(e))
    h.house.now += 600
    if first == "the delete":
        saved(h, "apple", name)
    h.house.settle()
    assert not h.house.store.all("events")
    assert not any(h.house.people[x].all() for x in ("google", "apple"))


@pytest.mark.parametrize(("name", "tz"), [("GB", "Europe/London"), ("Japan", "Asia/Tokyo")])
def test_outlook_knows_a_zone_by_its_old_name(tmp_path: Path, name: str, tz: str) -> None:
    h = home(tmp_path, ("apple", "outlook"), NEW_YORK | {"tz": tz})
    saved(h, "apple", name)
    h.house.step("apple")
    h.say("events", "wall.1", set={"location": "Hall"})
    h.rest()
    assert h.event("outlook").location == "Hall"


@pytest.mark.parametrize("way", ["copied", "split"])
@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_a_calendar_with_a_copy_is_linked_again(tmp_path: Path, who: str, way: str) -> None:
    for i in range(3):  # Outlook's ids are random, and no order of them may matter
        rule = "FREQ=WEEKLY" if way == "split" else ""
        h = home(tmp_path / str(i), (who,), NEW_YORK | {"rrule": rule})
        p, e = h.house.people[who], h.event(who)
        if way == "split":
            p.told([e.id], lambda p=p, e=e: p.split(e, "2027-11-14", {"title": "#2 Party"}))
        else:
            p.told([e.id], lambda p=p, e=e: p.copy(e, "#2 Party"))
        h.rest()
        e = h.event(who)
        p.told([e.id], lambda p=p, e=e: p.remove(e))
        h.say("events", "wall.1", set={"title": "#1 Supper"}, base=h.house.store.rev)
        h.rest()
        h.house.link_again(who)
        h.house.now += 60
        h.rest()
        assert sorted(e.title for e in h.here()) == ["#1 Supper", "#2 Party"]


@pytest.mark.parametrize("what", ["moved", "moved, with another rule", "deleted"])
@pytest.mark.parametrize(
    ("rule", "zone"),
    [
        ("", IN_OSLO),
        ("", {k: NEW_YORK[k] for k in ("start", "end")} | {"tz": "US/Eastern"}),
        ("FREQ=WEEKLY;COUNT=9", {k: NEW_YORK[k] for k in ("start", "end")} | {"tz": "US/Eastern"}),
    ],
)
@pytest.mark.parametrize("who", ["google", "apple"])
def test_a_page_that_had_not_seen_the_move_saves_another_zone(
    tmp_path: Path, who: str, rule: str, zone: dict[str, Any], what: str
) -> None:
    """We have read the move, and the page still shows the event as it was."""
    h = home(tmp_path, (who,), NEW_YORK | {"rrule": rule})
    base = h.house.store.rev
    new = rule if what == "moved" else "FREQ=DAILY;COUNT=5"
    p, e = h.house.people[who], h.event(who)
    if what == "deleted":
        p.told([e.id], lambda: p.remove(e))
    else:
        h.change(who, MOVED | {"tz": e.tz, "rule": new})
    h.house.now += 600
    h.house.step(who)
    h.say("events", "wall.1", set={**zone, "all_day": False, "rrule": rule}, base=base)
    h.house.settle()
    if what == "deleted":
        assert not h.here() and not p.all()
    else:
        e = h.rest()
        assert (e.start, e.tz, e.rule) == (MOVED["start"], "America/New_York", new)


def test_a_page_that_had_not_seen_the_move_names_another_time(tmp_path: Path) -> None:
    """Then it is a move too, and the later one. And who has seen the move can give the event another zone."""
    h = home(tmp_path, ("google",), NEW_YORK)
    base = h.house.store.rev
    h.say("events", "wall.1", who="phone", set=MOVED)
    h.say("events", "wall.1", set={**IN_OSLO, "start": "2027-10-18T01:00"}, base=base)
    assert h.rest().start == "2027-10-18T01:00"
    base = h.house.store.rev
    h.say(
        "events", "wall.1", set={"start": "2027-10-17T19:00", "end": "2027-10-17T20:30", "tz": "US/Eastern"}, base=base
    )
    assert h.rest().tz == "US/Eastern"
