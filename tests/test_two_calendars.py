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
