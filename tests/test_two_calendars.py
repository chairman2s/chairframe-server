"""Does the judge of two_calendars.py see what a program could do wrong? Each fault is done by hand, after all was
right, so none of this needs a program that has it. And the pretend people move an event as the services do."""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from chairframe.family import sync as _  # noqa: F401  (this tree's, before the tool looks for its own)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import family_stress as stress
import two_calendars as two

SERVICES = ("google", "outlook", "apple")
NEITHER = (False, False)


def begin(path: Path, service: str, rule: str = "", mirror: tuple[bool, bool] = NEITHER) -> two.TwoCalendars:
    """One event, made by a person in the first calendar, and all at rest and right."""
    t = two.TwoCalendars(path, 4, service, mirror, 0.0)
    w = {"title": "#1 Lunch", "location": "Hall", "notes": "", "start": "2027-05-04T13:00", "end": "2027-05-04T14:00"}
    t.want["#1"] = w | {"rule": rule, "date": {}, "home": 0}
    t.marks = t.h.marks = 1
    with t.at(0) as p:
        p.create(stress.Ev("", w["title"], w["location"], "", w["start"], w["end"], stress.HOME, rule))
    t.rest()
    t.check()
    return t


def found(t: two.TwoCalendars) -> set[str]:
    try:
        t.check()
    except stress.Broken as x:
        return {part.partition("]")[0] for part in str(x).split("[")[1:]}
    return set()


def title(t: two.TwoCalendars) -> None:
    t.wall(t.key("#1"), {"title": "#1 Supper"})


def another(t: two.TwoCalendars, mark: str) -> None:
    t.wall("x.1", {"title": mark, "start": "2027-05-04T13:00", "end": "2027-05-04T14:00", "all_day": False})


def there(t: two.TwoCalendars, calendar: int) -> None:
    t.h.marks += 1  # Apple's file is named after it
    with t.at(calendar) as p:
        p.create(stress.Ev("", "#1 Lunch", "Hall", "", "2027-05-04T13:00", "2027-05-04T14:00", stress.HOME))


def gone_there(t: two.TwoCalendars) -> None:
    with t.at(0) as p:
        p.remove(next(iter(p.all().values())))


def deleted(t: two.TwoCalendars) -> None:
    """The judge knows that somebody deleted it, and it is still everywhere."""
    del t.want["#1"]
    t.gone.add("#1")


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize(
    ("fault", "kind"),
    [
        (title, "edit lost"),
        (lambda t: t.wall(t.key("#1"), {"start": "2027-05-04T14:00", "end": "2027-05-04T15:00"}), "edit lost"),
        (lambda t: t.wall(t.key("#1"), None), "lost"),
        (lambda t: another(t, "#1 Lunch"), "double"),
        (lambda t: another(t, "#2 Lunch"), "nobody's"),
        (gone_there, "lost"),
        (lambda t: there(t, 0), "double"),
        (lambda t: there(t, 1), "put back"),
        (deleted, "came back"),
    ],
    ids=["text", "time", "lost here", "double here", "made up", "lost there", "double there", "put back", "came back"],
)
def test_what_the_judge_sees(tmp_path: Path, service: str, fault: Callable[[Any], None], kind: str) -> None:
    t = begin(tmp_path, service)
    fault(t)
    assert kind in found(t)


@pytest.mark.parametrize("service", SERVICES)
def test_moved_out_of_a_calendar_that_holds_only_its_own(tmp_path: Path, service: str) -> None:
    """It is in the other one then, here once, and not put back."""
    t = begin(tmp_path, service)
    t.h.now += 300
    t.move("#1", 0)
    assert [len(t.find(i, "#1")) for i in (0, 1)] == [0, 1]
    t.rest()
    assert found(t) == set()
    there(t, 0)
    assert "put back" in found(t)


def test_google_says_that_a_moved_event_is_gone(tmp_path: Path) -> None:
    """Of a series, and of a date of it that was changed: else no program could know it."""
    t = begin(tmp_path, "google", "FREQ=WEEKLY;COUNT=9")
    with t.at(0) as p:
        e = t.find(0, "#1")[0]
        p.change_date(e, "2027-05-18", stress.on_that(e, "2027-05-18") | {"title": "#1 Own"})
    t.want["#1"]["date"] = {"2027-05-18": "#1 Own"}
    t.rest()
    t.move("#1", 0)
    left, now = (t.h.google.calendars[c].events.values() for c in ("primary", "cal-2"))
    assert {x["status"] for x in left} == {"cancelled"}
    assert {x["status"] for x in now} == {"confirmed"}
    assert t.find(1, "#1")[0].dates["2027-05-18"]["title"] == "#1 Own"


def test_a_date_that_nobody_cancelled(tmp_path: Path) -> None:
    """Cancelled on every side alike, so only who knows what people did can see it."""
    t = begin(tmp_path, "google", "FREQ=WEEKLY;COUNT=9")
    t.wall(f"{t.key('#1')}@2027-05-18", {"cancelled": True}, "overrides")
    t.rest()
    assert "edit lost" in found(t)


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("back", [False, True])
def test_moved_there_and_back(tmp_path: Path, service: str, back: bool) -> None:
    """What came back to where it was has not been moved: with a calendar that holds all, ours and the event."""
    t = begin(tmp_path, service, mirror=(True, False))
    for side in (0, 1) if back else (0,):
        t.h.now += 300
        t.move("#1", side)
    assert t.want["#1"]["home"] == (0 if back else 1)
    t.rest()
    assert found(t) == set()
    assert [len(t.find(i, "#1")) for i in (0, 1)] == [1, 0 if back else 1]


@pytest.mark.parametrize("when", [True, False])
def test_ours_and_the_event_change_places(tmp_path: Path, when: bool) -> None:
    """Where nobody says when a file came, it stays in both. Where the server does, the last move counts."""
    t = begin(tmp_path, "apple", mirror=(True, False))
    t.h.apple.says_when = t.second_dav.says_when = when
    t.move("#1", 0)
    t.rest()
    t.check()
    ids = [e.id for i in (0, 1) for e in t.find(i, "#1")]
    t.h.now += 300
    t.move("#1", 0)
    t.h.now += 300
    t.r.choice = lambda all: next(e for e in all if e.id == ids[1])  # type: ignore[method-assign]
    t.move("#1", 1)
    del t.r.choice
    assert t.want["#1"].get("both") is not when and t.want["#1"]["home"] == 0
    t.rest()
    assert found(t) == set()
    assert [len(t.find(i, "#1")) for i in (0, 1)] == [1, 0 if when else 1]


def test_two_copies_changed_before_we_read_either(tmp_path: Path) -> None:
    """One of the two stands, and the same on every side. Nothing else does."""
    t = begin(tmp_path, "google", mirror=(True, False))
    for told, kinds in (({0: "#1 Lunch", 1: "#1 Supper"}, set()), ({0: "#1 Swim", 1: "#1 Supper"}, {"edit lost"})):
        t.want["#1"]["title"], t.told = "#1 Supper", {("#1", "title"): told}
        assert found(t) == kinds
        t.want["#1"]["title"] = "#1 Lunch"


def test_a_date_named_in_two_copies_is_the_same_everywhere(tmp_path: Path) -> None:
    t = begin(tmp_path, "google", "FREQ=WEEKLY;COUNT=9", (True, False))
    key, day = t.key("#1"), "2027-05-18"
    t.want["#1"]["date"] = {day: "#1 Supper"}
    for here, kinds in (("#1 Swim", set()), ("#1 Party", {"edit lost"})):
        t.wall(f"{key}@{day}", {"title": here}, "overrides")
        t.rest()
        t.want["#1"]["date"], t.told = {day: "#1 Supper"}, {("#1", day): {0: "#1 Swim", 1: "#1 Supper"}}
        assert found(t) >= kinds and bool(found(t)) is bool(kinds)
    t.wall(f"{key}@{day}", {"title": "#1 Swim"}, "overrides")
    t.rest()
    t.wall(f"{key}@{day}", {"title": "#1 Supper"}, "overrides")  # the one value here, and the other there
    t.told = {("#1", day): {0: "#1 Swim", 1: "#1 Supper"}}
    assert "edit lost" in found(t)


def test_times_of_two_copies_are_not_mixed(tmp_path: Path) -> None:
    t = begin(tmp_path, "google", mirror=(True, False))
    said = {
        "start": {0: "2027-05-04T13:00", 1: "2027-05-04T12:00"},
        "end": {0: "2027-05-04T14:00", 1: "2027-05-04T15:00"},
    }
    for end, kinds in (("2027-05-04T14:00", set()), ("2027-05-04T15:00", {"edit lost"})):
        t.wall(t.key("#1"), {"start": "2027-05-04T13:00", "end": end, "tz": stress.HOME, "all_day": False})
        t.rest()
        t.want["#1"] |= {"start": "2027-05-04T12:00", "end": "2027-05-04T15:00"}
        t.told = {("#1", k): v for k, v in said.items()}
        assert found(t) == kinds


def test_google_keeps_nothing_dead_of_an_event_that_comes_back(tmp_path: Path) -> None:
    t = begin(tmp_path, "google", "FREQ=WEEKLY;COUNT=9")
    with t.at(0) as p:
        e = t.find(0, "#1")[0]
        p.change_date(e, "2027-05-18", stress.on_that(e, "2027-05-18") | {"title": "#1 Own"})
    t.move("#1", 0)
    there = t.h.google.calendars["cal-2"].events
    for i in [i for i, x in there.items() if x.get("recurringEventId")]:
        del there[i]
    t.move("#1", 1)
    assert t.find(0, "#1")[0].dates.get("2027-05-18", "as the series") == "as the series"
    t.rest()
    assert found(t) == set()


@pytest.mark.parametrize(
    ("service", "ids", "readable", "limit"),
    [
        ("google", True, True, False),
        ("apple", True, True, False),
        ("outlook", True, True, True),  # no answer tells it from a delete of the event where it was
        ("outlook", False, True, False),  # the old id finds nothing, and a deleted one is found
        ("outlook", False, False, True),
    ],
)
@pytest.mark.parametrize("gone", ["everywhere", "here"])
def test_one_of_two_in_a_calendar_is_deleted(
    tmp_path: Path, service: str, ids: bool, readable: bool, limit: bool, gone: str
) -> None:
    """The one that was just moved, before we have read it. The event is to stay; where that cannot be known it may be
    gone, but then from all sides, and it is counted."""
    t = begin(tmp_path, service, mirror=(True, True))
    t.same_id, t.h.outlook.keeps_deleted_readable = ids, readable
    t.move("#1", 0)
    new = next(e for e in t.find(1, "#1") if (e.id, 1) not in t.stood)
    t.take_one("#1", 1, new)
    assert [len(t.find(i, "#1")) for i in (0, 1)] == [0, 1]
    t.wall(t.key("#1"), None)  # the program takes it for deleted
    if gone == "everywhere":
        left = t.find(1, "#1")[0]
        with t.at(1) as p:
            p.remove(left)
    excused = limit and gone == "everywhere"
    assert ("lost" in found(t)) is not excused
    assert t.limits == excused
