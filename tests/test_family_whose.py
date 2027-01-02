"""Whose change is it? The one answer to that (chairframe/family/whose.py), for every combination of what a date was,
what its series was and is, and what we wrote; and what a merge makes of it."""

from __future__ import annotations

import itertools
from dataclasses import replace
from typing import Any

import pytest

from chairframe.family.model import Series
from chairframe.family.sync import merge, units
from chairframe.family.whose import CANCELLED, OURS, PERSON, SAME, SERIES, edits, whose

DAY = "2027-11-08"
WEEKLY = Series(
    title="Old", start="2027-11-01T10:00", end="2027-11-01T11:00", tz="Europe/Oslo", rrule="FREQ=WEEKLY;COUNT=5"
)
TITLES = ["Old", "New", "Its", "Sent", "Else"]


@pytest.mark.parametrize("now, was, series, before", list(itertools.product(TITLES, repeat=4)))
@pytest.mark.parametrize("wrote", [(), ("Sent",), ("Sent", "Its")])
def test_every_combination(now: str, was: str, series: str, before: str, wrote: tuple[str, ...]) -> None:
    got = whose(now, was, series, before, wrote)
    if now == was:
        assert got == SAME
    elif now in wrote:
        assert got == OURS
    elif now == series and series != before:
        assert got == SERIES
    else:
        assert got == PERSON


SAID = {  # part: what the date may have of its own, the same as the old series, and the same as the new one
    "title": ({"title": "Its"}, {"title": "Else"}, {"title": "Old"}, {"title": "New"}),
    "location": ({"location": "Its"}, {"location": "Else"}, {"location": ""}, {"location": "New"}),
    "notes": ({"notes": "Its"}, {"notes": "Else"}, {"notes": ""}, {"notes": "New"}),
    "start": (
        {"start": f"{DAY}T18:00", "end": f"{DAY}T19:00"},
        {"start": f"{DAY}T20:00", "end": f"{DAY}T21:00"},
        {"start": f"{DAY}T10:00", "end": f"{DAY}T11:00"},
        {"start": f"{DAY}T12:00", "end": f"{DAY}T13:00"},
    ),
}
RENAMED: dict[str, dict[str, Any]] = {
    "title": {"title": "New"},
    "location": {"location": "New"},
    "notes": {"notes": "New"},
    "start": {"start": "2027-11-01T12:00", "end": "2027-11-01T13:00"},
}


def series(part: str, changed: bool, own: dict[str, Any] | None = None) -> Series:
    return replace(WEEKLY, **(RENAMED[part] if changed else {}), overrides={DAY: own} if own else {})


def shown(part: str, own: dict[str, Any] | None, changed: bool) -> Any:
    """What a person sees of that part on that date."""
    if own:
        return tuple(own.values())
    s = RENAMED[part] if changed else {"title": "Old", "start": WEEKLY.start, "end": WEEKLY.end}
    names = ("start", "end") if part == "start" else (part,)
    return tuple((DAY + s[n][10:]) if part == "start" else s.get(n, "") for n in names)


@pytest.mark.parametrize("changed", [False, True], ids=["the series stays", "the series changes"])
@pytest.mark.parametrize("part", SAID)
def test_what_a_person_changed_of_a_date(part: str, changed: bool) -> None:
    for now, was in itertools.product([None, CANCELLED, *SAID[part]], repeat=2):
        was_units, now_units = units(series(part, False)), units(series(part, changed))
        got = edits(DAY, now, was, now_units, was_units)
        if now is CANCELLED or was is CANCELLED:
            due: set[str] = set() if now is was else {"cancelled"}
            if (
                was is CANCELLED
                and now
                and now is not CANCELLED
                and shown(part, now, changed) != shown(part, None, changed)
            ):
                due.add(part)  # it was put back, and given that
            if was is CANCELLED and now is not CANCELLED:
                assert "cancelled" in got
            assert got == due, (now, was)
            continue
        a, b = shown(part, now, changed), shown(part, was, False)
        went_along = changed and a == shown(part, None, True)
        assert got == (set() if a == b or went_along else {part}), (now, was)


# -- what a merge makes of that. Here and there had agreed; "here" is the hub, and what either did since:
DID = ("nothing", "cancelled", "edited", "went along", "set back")
OWN = {"title": "Its"}


def side(did: str, had: dict[str, Any] | None, renamed: bool) -> Series:
    own = {"nothing": had, "cancelled": CANCELLED, "edited": {"title": "Else"}, "went along": None, "set back": None}
    return series("title", renamed or did == "went along", own[did])


@pytest.mark.parametrize("newer", ["here", "there"])
@pytest.mark.parametrize("had", [None, OWN, CANCELLED], ids=["nothing", "a title", "cancelled"])
@pytest.mark.parametrize("there", DID)
@pytest.mark.parametrize("here", DID)
def test_a_merge_of_a_date(here: str, there: str, had: dict[str, Any] | None, newer: str) -> None:
    old = units(series("title", False, had))
    a, b = side(here, had, False), side(there, had, False)
    got = merge(a, b, old, old, lambda unit, f: 20.0 if newer == "here" else 0.0, lambda _: 10.0).get(f"o:{DAY}")
    acts = {"here": here, "there": there}
    does = {w for w, did in acts.items() if did not in ("nothing", "went along")}
    # Setting back what was not there is nothing, and so is cancelling what is cancelled
    for w, did in acts.items():
        if (did == "set back" and had is None) or (did == "cancelled" and had is CANCELLED):
            does.discard(w)
        if did == "went along" and had is CANCELLED:
            does.add(w)  # it is there again, and no series does that
    cancels = {w for w in does if acts[w] == "cancelled"}
    if not does:
        # The old title goes when its series was renamed under it in a calendar that gives it to all dates
        along = "went along" in acts.values()
        assert got == (None if along or had is None else had)
    elif cancels and cancels == does:
        assert got == CANCELLED  # nobody edited it: whatever else looks different is not a word against it
    elif "edited" in {acts[w] for w in does}:
        assert got == {"title": "Else"} or (got is None and does - {w for w in does if acts[w] == "edited"} - cancels)
    else:
        assert got != had


@pytest.mark.parametrize("part", ["title", "location", "notes"])
@pytest.mark.parametrize("own", [True, False], ids=["it had that of its own", "it had a time of its own"])
@pytest.mark.parametrize("newer", [0.0, 20.0])
def test_a_series_changed_in_google_does_not_bring_a_cancelled_date_back(part: str, own: bool, newer: float) -> None:
    """Google gives every date the new text; the date was cancelled here at about the same time."""
    had = SAID[part][0] if own else SAID["start"][0]
    old = units(series(part, False, had))
    here, there = series(part, False, CANCELLED), series(part, True, None if own else had)
    got = merge(here, there, old, old, lambda unit, f: newer, lambda _: 10.0)
    assert got[f"o:{DAY}"] == CANCELLED
    got = merge(there, here, old, old, lambda unit, f: newer, lambda _: 10.0)  # and the other way round
    assert got[f"o:{DAY}"] == CANCELLED


def test_what_people_gave_a_date_before_they_cancelled_it_stays_when_an_edit_puts_it_back() -> None:
    old = units(series("title", False))
    here, there = series("title", False, CANCELLED), series("title", False, {"location": "There"})
    got = merge(here, there, old, old, lambda unit, f: 20.0, lambda _: 10.0, beneath=lambda unit: {"title": "Its"})
    assert got[f"o:{DAY}"] == {"title": "Its", "location": "There"}


def test_notes_that_lost_an_empty_line_are_no_edit() -> None:
    u = units(WEEKLY)
    assert edits(DAY, {"notes": "a\nb"}, {"notes": "a\n\nb"}, u, u) == set()
    assert edits(DAY, {"notes": "a\nc"}, {"notes": "a\n\nb"}, u, u) == {"notes"}


def test_a_date_at_its_moment_in_another_zone_is_no_edit() -> None:
    u = units(WEEKLY)
    was = {"start": f"{DAY}T18:00", "end": f"{DAY}T19:00"}
    now = {"start": f"{DAY}T17:00", "end": f"{DAY}T18:00"}
    assert edits(DAY, now, was, u, u, ("UTC", "")) == set()
    assert edits(DAY, now, was, u, u) == {"start"}


@pytest.mark.parametrize("pending", [True, False])
def test_a_date_keeps_its_hours_when_our_change_of_zone_was_refused(pending: bool) -> None:
    """We moved the series to Oslo and the write was refused: somebody had moved it too, and put the date back to it.
    The hours of the date are still those of Tokyo, also when what we sent is not known to have arrived."""
    day, own = "o:2027-10-08", {"start": "2027-10-08T16:00", "end": "2027-10-08T17:00"}
    was = ["2027-10-08T07:30", "2027-10-08T08:00", "Asia/Tokyo"]
    hub = Series(title="A", start="2027-03-27T20:30", end="2027-03-27T21:00", tz="Europe/Oslo", rrule="FREQ=WEEKLY")
    there = Series(title="A", start="2027-10-08T00:30", end="2027-10-08T01:00", tz="Asia/Tokyo", rrule="FREQ=WEEKLY")
    both = units(hub) | {day: own}
    sr = both | {"when": was}
    sh = both | {"when": {"?": 1} if pending else was}
    got = merge(hub, there, sh, sr, lambda unit, f: 0.0, lambda _: 10.0, {day: own})
    assert got["when"][2] == "Asia/Tokyo" and got.get(day) is None


SINGLE = {"title": "A", "start": "2027-03-28T10:00", "end": "2027-03-28T11:00", "tz": "UTC"}
ZONED = SINGLE | {"start": "2027-03-28T12:00", "end": "2027-03-28T13:00", "tz": "Europe/Oslo"}  # the same moments
MOVED = SINGLE | {"start": "2027-04-02T08:00", "end": "2027-04-02T09:00"}


@pytest.mark.parametrize("newer", [0.0, 20.0], ids=["the other is newer", "the hub is newer"])
@pytest.mark.parametrize("rrule", ["", "FREQ=YEARLY"])
@pytest.mark.parametrize("zoned_here", [True, False])
def test_another_zone_for_the_same_moments_does_not_beat_a_move(zoned_here: bool, rrule: str, newer: float) -> None:
    """Of a single event. The dates of a series that got another zone are at another time in half of the year."""
    moved, zoned = Series(**MOVED, rrule=rrule), Series(**ZONED)
    hub, there = (zoned, moved) if zoned_here else (moved, zoned)
    was = units(Series(**SINGLE))
    got = merge(hub, there, was, was, lambda unit, f: newer, lambda _: 10.0)
    assert got["when"] == units(moved)["when"] and got["rrule"] == rrule
    was |= {"rrule": "FREQ=DAILY"}
    hub, there = replace(hub, rrule="FREQ=DAILY"), replace(there, rrule="FREQ=DAILY")
    got = merge(hub, there, was, was, lambda unit, f: newer, lambda _: 10.0)
    assert got["when"] == units(hub if newer else there)["when"]
