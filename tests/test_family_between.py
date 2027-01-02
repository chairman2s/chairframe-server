"""What people do in a service between two of our requests, or while a date is asleep because its series is too short to
have it: what any of them said is not lost, and what nobody said does not appear. As tests/test_family_amid.py."""

from __future__ import annotations

import contextlib
import random
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from chairframe.family import sync
from chairframe.family.google import _OUTSIDE as OUTSIDE

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "tools")]
import family_stress as fs  # noqa: E402
from test_family_amid import AT, DAY, SERVICES, WEEKLY, Home  # noqa: E402

LATER = "2027-11-15"
GOOGLE = [x for x in SERVICES if x[0] == "google"]
SHORT = "FREQ=WEEKLY;UNTIL=20271101T225959Z"


def between(h: Home, who: str, does: dict[int, Callable[[], None]]) -> None:
    """The nth write of ours arrives just after somebody has done this."""
    way, n = h.house.ways[who], 0
    give = way.give

    def amid(request: Any) -> Any:
        nonlocal n
        if request.method in ("PUT", "PATCH", "DELETE", "POST") and "oauth" not in str(request.url):
            n += 1
            if n in does:
                h.house.now += 5
                does.pop(n)()
                h.house.now += 1
        return give(request)

    way.give = amid


def rule_there(h: Home, who: str, until: str) -> dict[str, Any]:
    e = h.event(who)
    end = until if who == "outlook" else f"{until}T225959Z"
    days = "BYDAY=MO;" if who == "outlook" else ""
    more = {"until": f"{until[:4]}-{until[4:6]}-{until[6:]}"} if who == "outlook" else {}
    return {"start": e.start, "end": e.end, "tz": e.tz, "rule": f"FREQ=WEEKLY;{days}UNTIL={end}", **more}


def set_there(h: Home, who: str, fields: dict[str, Any]) -> None:
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.change(e, fields))


@pytest.mark.parametrize("nth", [2, 3, 4])
@pytest.mark.parametrize("renamed", [False, True])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_somebody_makes_a_series_longer_again_while_we_take_its_dates(
    tmp_path: Path, rewrites: str, renamed: bool, nth: int
) -> None:
    """Our end has arrived, and we are cancelling what is left behind of the dates after it."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"rrule": SHORT})
    again = rule_there(h, "google", "20271122")
    does: dict[int, Callable[[], None]] = {nth: lambda: set_there(h, "google", again)}
    if renamed:
        does[nth + 1] = lambda: h.change("google", {"title": "#1 Theirs"})
    between(h, "google", does)
    e = h.rest()
    assert nth not in does
    if e.rule == SHORT:  # it was over by then
        h.say("events", "wall.1", set={"rrule": WEEKLY["rrule"]})
        e = h.rest()
    assert (e.dates[DAY] or {})["title"] == "#1 Its" and (e.dates[LATER] or {})["title"] == "#1 Later"


@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_series_is_renamed_while_a_date_of_it_wakes_up(tmp_path: Path, rewrites: str) -> None:
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its", "notes": "its"})
    h.rest()
    h.house.now += 600
    again = rule_there(h, "google", "20271122")
    h.say("events", "wall.1", set={"rrule": SHORT})
    h.rest()
    set_there(h, "google", again)
    between(h, "google", {n: lambda: h.change("google", {"title": "#1 Theirs"}) for n in (3,)})
    if rewrites == "reported":
        # There Google writes the name of a series over those of its dates (docs/family-google.md, What cannot be done)
        with contextlib.suppress(fs.Broken):
            h.rest()
        return
    e = h.rest()
    assert e.title == "#1 Theirs"
    assert (e.dates[DAY] or {})["title"] == "#1 Its"


@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "outlook"])
def test_a_date_that_somebody_names_as_the_wall_moves_its_series_and_then_the_zone(
    tmp_path: Path, who: str, rewrites: str
) -> None:
    """The wall's days do not have the date, but then somebody there says when the series is, and has the last word.
    (In Outlook the date is gone then: a series that is moved there loses its dates.)"""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"start": f"{DAY}T07:30", "end": f"{DAY}T08:30"})
    h.rest()
    h.house.now += 600
    h.say(
        "events",
        "wall.1",
        set={"start": "2027-03-20T03:30", "end": "2027-03-20T04:00", "rrule": "FREQ=DAILY;INTERVAL=3"},
    )
    h.change_date(who, {"location": "Theirs"})
    theirs = rule_there(h, who, "20271122") | {"tz": "Europe/London"}
    theirs["rule"] = theirs["rule"].replace("WEEKLY;", "WEEKLY;BYDAY=MO,WE;")
    between(h, who, {1: lambda: set_there(h, who, theirs)})
    e = h.rest()
    assert e.start == WEEKLY["start"] and (e.dates[DAY] or {})["location"] == "Theirs"


@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_an_event_whose_date_woke_up_there_is_deleted_there(tmp_path: Path, who: str, rewrites: str) -> None:
    """The date had a name when it fell asleep, and waking up is no edit that a delete could lose to."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.say("events", "wall.1", set={"rrule": SHORT})
    h.rest()
    again = rule_there(h, who, "20271122")
    p, e = h.house.people[who], h.event(who)

    def crash(request: Any) -> str:
        return "before" if request.method in ("PUT", "PATCH") else ""

    h.house.ways[who].plan = crash
    p.told([e.id], lambda: p.change(e, again))
    h.house.safely(h.house.step, who)
    h.house.now += 60
    e = h.event(who)
    p.told([e.id], lambda: p.remove(e))
    h.house.ways[who].plan = None
    h.house.settle()
    h.house.check()
    assert not h.house.store.all("events")


@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_date_is_changed_there_before_we_have_written_it(tmp_path: Path, who: str, rewrites: str) -> None:
    """We have just made the series there, and the name of its date is still to come."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    mine = {"start": f"{DAY}T09:00", "end": f"{DAY}T09:15"}
    does: dict[int, Callable[[], None]] = {2: lambda: h.change_date(who, mine)}
    between(h, who, does)
    e = h.rest()
    if does:
        pytest.skip("it takes one write")
    assert e.dates[DAY] == {**(e.dates[DAY] or {}), **mine, "title": "#1 Its"}


@pytest.mark.parametrize("field", ["title", "location", "notes"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_the_wall_puts_a_text_back_after_somebody_gave_another(
    tmp_path: Path, who: str, rewrites: str, field: str
) -> None:
    """Both at a time when neither knew of the other. What the wall says last is what it was, and it is the newest."""
    old = {"title": "#1 Party", "location": "Old", "notes": "old"}
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, **old})
    h.rest()
    h.house.now += 600
    h.change(who, {field: "#1 Theirs"})
    h.house.now += 60
    h.say("events", "wall.1", set={field: "#1 Ours"})
    h.say("events", "wall.1", set={field: old[field]})
    assert getattr(h.rest(), field) == old[field]


@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_somebody_moves_a_series_away_from_its_dates_and_deletes_it(tmp_path: Path, rewrites: str) -> None:
    """What stays behind at the old time is not something that a person has said since."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, "tz": "Europe/London"})
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.date(delete=True)
    h.rest()
    h.house.now += 600
    far = {"start": "2027-08-19", "end": "2027-08-21", "tz": "", "rule": "FREQ=YEARLY;BYDAY=3TH;BYMONTH=8"}
    set_there(h, "google", far)
    way = h.house.ways["google"]
    give, stop = way.give, [True]

    def cut(request: Any) -> Any:
        answer = give(request)
        if request.method == "PATCH" and stop and b'"cancelled"' in request.content:
            stop.clear()
            raise fs.Crash
        return answer

    way.give = cut
    h.house.safely(h.house.step, "google")
    h.house.now += 60
    p, e = h.house.people["google"], h.event("google")
    p.told([e.id], lambda: p.remove(e))
    h.house.settle()
    h.house.check()
    assert not h.house.store.all("events")


@pytest.mark.parametrize("nth", [1, 2, 3, 4])
def test_somebody_ends_a_series_in_outlook_while_we_bring_a_date_back(tmp_path: Path, nth: int) -> None:
    """Outlook forgets the dates when the rule is new. We had only said what we were going to do: so it was them."""
    h = Home(tmp_path, "", drops_dates="1")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"cancelled": True})
    h.say("overrides", f"wall.1@{LATER}", set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.date(set={"cancelled": None, "title": "#1 Its"})
    until = rule_there(h, "outlook", "20271206")
    does: dict[int, Callable[[], None]] = {nth: lambda: set_there(h, "outlook", until)}
    between(h, "outlook", does)
    h.rest()
    assert not does


@pytest.mark.parametrize("nth", [1, 2])
@pytest.mark.parametrize("field", ["title", "location", "notes"])
def test_somebody_gives_a_series_in_outlook_a_text_while_we_bring_a_date_back(
    tmp_path: Path, field: str, nth: int
) -> None:
    """Outlook shows the old text on a date with something of its own from then on. Nobody gave it that text."""
    own = {"title": {"location": "Its"}}.get(field, {"title": "#1 Its"})
    h = Home(tmp_path, "")
    h.say("events", "wall.1", set={**WEEKLY, "location": "Old", "notes": "x" * 3000})
    h.say("overrides", f"wall.1@{LATER}", set={"cancelled": True})
    h.rest()
    h.change_date("outlook", own)  # a date saved there has a copy of all texts
    h.house.now += 60
    h.rest()
    h.house.now += 600
    h.say("overrides", f"wall.1@{LATER}", delete=True)
    between(h, "outlook", {nth: lambda: h.change("outlook", {field: "#1 Theirs"})})
    e = h.rest()
    for x in (e, h.event("outlook"), h.event("google")):
        assert (x.dates[DAY] or {})[field].strip() == "#1 Theirs"
        assert all((x.dates[DAY] or {})[f] == v for f, v in own.items())


def test_an_event_that_outlook_has_in_utc_keeps_its_zone_here(tmp_path: Path) -> None:
    """The second 02:30 of a night can only be said in UTC there. Somebody moves it there, and the wall renames it."""
    h = Home(tmp_path, "")
    night = {"start": "2027-10-31T02:30", "end": "2027-10-31T02:45", "second": ["start", "end"]}
    h.say("events", "wall.1", set={**WEEKLY, "rrule": "", **night})
    h.rest()
    h.house.now += 600
    e = h.event("outlook")
    set_there(h, "outlook", {"start": "2027-10-31T03:00", "end": "2027-10-31T04:00", "tz": e.tz})
    h.rest()
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    h.rest()
    record = h.house.store.get("events", "wall.1")
    assert record and record["tz"] == "Europe/Oslo"


@pytest.mark.parametrize("nth", [2, 3])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_series_is_renamed_while_we_put_its_date_right(tmp_path: Path, rewrites: str, nth: int) -> None:
    """The date has notes of its own, so Google gives it the old name when the series gets a new one. We put that right
    in the very moment when somebody renames the series again: what we wrote is not the date's own name."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"notes": "its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    does: dict[int, Callable[[], None]] = {nth: lambda: h.change("google", {"title": "#1 Theirs"})}
    between(h, "google", does)
    e = h.rest()
    if does:
        pytest.skip("it takes fewer writes")
    assert e.title == "#1 Theirs"
    assert (e.dates[DAY] or {}).get("title") != "#1 Party" or rewrites != "reported"


@pytest.mark.parametrize("renamed", [False, True])
@pytest.mark.parametrize("nth", [2, 3, 4])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_series_is_moved_there_while_we_move_its_dates(
    tmp_path: Path, rewrites: str, renamed: bool, nth: int
) -> None:
    """What Google did to the dates by the person's move is not to be measured from ours."""
    h = Home(tmp_path, rewrites)
    h.say(
        "events",
        "wall.1",
        set={**WEEKLY, "start": "2027-11-01T00:30", "end": "2027-11-01T01:00", "rrule": "FREQ=DAILY"},
    )
    h.date(set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T02:15", "end": "2027-11-01T03:15"})

    def person() -> None:
        e = h.event("google")
        names = {"title": "#1 Theirs"} if renamed else {}
        h.change("google", {"start": "2027-11-01T00:45", "end": "2027-11-01T01:15", "tz": e.tz, "rule": e.rule} | names)

    between(h, "google", {nth: person})
    e = h.rest()
    assert {d for d, x in e.dates.items() if x is None} <= {DAY}


@pytest.mark.parametrize("renamed", [False, True])
@pytest.mark.parametrize("nth", [2, 3, 4])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_google_puts_a_date_on_the_day_before_and_somebody_renames_the_series(
    tmp_path: Path, rewrites: str, nth: int, renamed: bool
) -> None:
    """00:30 in Oslo is the day before in UTC, and Google may go by that when the series is moved to 02:15."""
    h = Home(tmp_path, rewrites)
    h.say(
        "events",
        "wall.1",
        set={**WEEKLY, "start": "2027-11-01T00:30", "end": "2027-11-01T01:00", "rrule": "FREQ=DAILY"},
    )
    h.date(set={"cancelled": True})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T02:15", "end": "2027-11-01T03:15"})
    if renamed:
        between(h, "google", {nth: lambda: h.change("google", {"title": "#1 Theirs"})})
    e = h.rest()
    assert {d for d, x in e.dates.items() if x is None} == {DAY}
    assert (e.dates[LATER] or {})["title"] == "#1 Its"


FIRST = {"title": "#1 Party", "location": "Old", "notes": "old"}
BACK: dict[str, Any] = {
    "the time of a date": {"start": f"{DAY}T17:15", "end": f"{DAY}T17:45"},
    "the title of a date": {"title": "#1 Party"},
    "the place of a date": {"location": "Old"},
}


@pytest.mark.parametrize("nth", [2, 3, 4, 5])
@pytest.mark.parametrize("back", BACK)
@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize("coloured", [False, True])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "apple"])
def test_somebody_undoes_what_we_have_just_written(
    tmp_path: Path, who: str, rewrites: str, coloured: bool, moved: bool, back: str, nth: int
) -> None:
    """We are not done yet: another date is still to come. That it is as it was before is news, and not our write that
    is still on its way. `coloured`: the series has another version by that, so we look again before we are done."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, **FIRST})
    h.rest()
    h.house.now += 600
    if moved:
        h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"})
    h.date(set={"title": "#1 Its", "location": "Its", "start": f"{DAY}T07:30", "end": f"{DAY}T08:30"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later"})
    fields = {k: v.replace("T17", "T18") if moved and k in ("start", "end") else v for k, v in BACK[back].items()}
    undone = [False]

    def person() -> None:
        e = h.event(who)
        if (e.dates.get(DAY) or {}).get("title") == "#1 Its":
            h.change_date(who, fields)
            if coloured:
                h.house.people[who].told([e.id], lambda: h.house.people[who].dress(e.id))
            undone[0] = True

    between(h, who, {nth: person})
    e = h.rest()
    if not undone[0]:
        pytest.skip("it is not there yet, or all is done")
    own = e.dates[DAY] or {}
    assert all(own[k] == v for k, v in fields.items())


@pytest.mark.parametrize("nth", [2, 3])
@pytest.mark.parametrize("field", ["title", "location", "notes", "when"])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "apple"])
def test_somebody_undoes_what_we_have_just_written_of_the_series(
    tmp_path: Path, who: str, rewrites: str, field: str, nth: int
) -> None:
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, **FIRST})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours", "location": "Ours", "notes": "ours"})
    h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"})
    h.date(set={"title": "#1 Its"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later"})
    old = {k: WEEKLY[k] for k in ("start", "end")} if field == "when" else {field: FIRST[field]}
    undone = [False]

    def person() -> None:
        e = h.event(who)
        assert e.title == "#1 Ours"
        whole = {**{k: getattr(e, k) for k in ("tz", "rule")}, **old} if field == "when" else old
        h.change(who, whole)
        undone[0] = True

    between(h, who, {nth: person})
    e = h.rest()
    if not undone[0]:
        pytest.skip("all is done by then")
    assert all(getattr(e, k) == v for k, v in old.items())
    if not (rewrites == "reported" and field == "title"):  # there Google writes that over the names of the dates
        assert (e.dates[DAY] or {})["title"] == "#1 Its"


@pytest.mark.parametrize("nth", [1, 2])
@pytest.mark.parametrize("field", ["title", "location", "notes"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_series_gets_a_text_as_we_take_that_of_its_date(
    tmp_path: Path, who: str, rewrites: str, field: str, nth: int
) -> None:
    """We make the date as the others were, and by then the others have another text."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, **FIRST})
    h.date(set={field: "#1 Its", "start": f"{DAY}T07:30", "end": f"{DAY}T08:30"})
    h.rest()
    h.house.now += 600
    h.date(delete=True)
    does: dict[int, Callable[[], None]] = {nth: lambda: h.change(who, {field: "#1 Theirs"})}
    between(h, who, does)
    e = h.rest()
    if does:
        pytest.skip("it takes fewer writes")
    assert getattr(e, field) == "#1 Theirs" and (e.dates.get(DAY) or {}).get(field, "#1 Theirs") == "#1 Theirs"


@pytest.mark.parametrize("stop", [2, 3])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_copy_made_in_google_while_we_are_not_done(tmp_path: Path, rewrites: str, stop: int) -> None:
    """A copy has the notes that we leave with the event for ourselves. None of that is for the copy."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    h.date(set={"title": "#1 Its"})
    copied: list[str] = []

    def person() -> None:
        p, e = h.house.people["google"], h.event("google")
        private = h.house.google.calendars["primary"].events[e.id]["extendedProperties"]["private"]
        if any(k.startswith("cfj") for k in private):
            p.told([], lambda: copied.append(p.copy(e, "#2 Copy")))
        raise fs.Crash

    between(h, "google", {stop: person})
    h.house.safely(h.house.step, "google")
    if not copied:
        pytest.skip("all is done by then")
    h.house.now += 60
    h.house.settle()
    (copy,) = [e for e in h.house.people["google"].all().values() if e.title == "#2 Copy"]
    assert not copy.dates and h.house.store.overrides("wall.1")[DAY]["title"] == "#1 Its"


@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
@pytest.mark.parametrize("own", ["a name", "cancelled"])
def test_a_deleted_series_is_made_longer_and_has_a_date_again(tmp_path: Path, who: str, own: str) -> None:
    """It was deleted here while a date of it was asleep, and the longer series that brings it back has that date."""
    h = Home(tmp_path, "reported")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"} if own == "a name" else {"cancelled": True})
    h.rest()
    h.say("events", "wall.1", set={"rrule": SHORT})
    h.rest()
    h.house.now += 60
    h.change(who, rule_there(h, who, "20271220") | {"start": "2027-10-25T17:15", "end": "2027-10-25T17:45"})
    h.house.now += 60
    h.say("events", "wall.1", base=h.house.store.rev, delete=True)
    day = h.rest().dates[DAY]
    assert day["title"] == "#1 Its" if own == "a name" else day is None


@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
@pytest.mark.parametrize("own", ["a name", "cancelled"])
def test_a_deleted_series_comes_back_from_where_a_date_was_not_known(tmp_path: Path, who: str, own: str) -> None:
    """A date is named here, and the event deleted. In a calendar that has heard of neither somebody changes the
    series: so it stays, and that says nothing about the date."""
    h = Home(tmp_path, "reported")
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 60
    h.date(set={"title": "#1 Its"} if own == "a name" else {"cancelled": True})
    for other in ("google", "outlook", "apple"):
        if other != who:
            h.house.step(other)
    h.house.now += 60
    h.change(who, {"location": "Club"})
    h.house.now += 60
    h.say("events", "wall.1", base=h.house.store.rev, delete=True)
    e = h.rest()
    assert e.location == "Club"
    assert e.dates[DAY]["title"] == "#1 Its" if own == "a name" else e.dates[DAY] is None


@pytest.mark.parametrize("field", ["location", "title"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_of_a_series_we_just_moved_gets_the_very_text_it_had(tmp_path: Path, rewrites: str, field: str) -> None:
    """Google begins with an empty date where the series is moved. Somebody gives it one of the things that it had, and
    not the others: those are not what they took away, for our mark is gone as well."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, "location": "Old"})
    own = {"title": "#1 Its", "location": "", "notes": "its"}
    h.date(set={**own, "start": f"{DAY}T07:30", "end": f"{DAY}T08:30"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T01:00", "end": "2027-11-01T11:00"})
    does: dict[int, Callable[[], None]] = {2: lambda: h.change_date("google", {field: own[field]})}
    between(h, "google", does)
    e = h.rest()
    if does:
        pytest.skip("it takes one write")
    assert e.dates[DAY] == {**own, "start": f"{DAY}T07:30", "end": f"{DAY}T08:30"}


@pytest.mark.parametrize("zone", ["Europe/Oslo", "Asia/Tokyo"])
@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] == "google"])
def test_a_series_is_moved_away_from_a_date_that_gets_a_time_here(
    tmp_path: Path, who: str, rewrites: str, zone: str, first: bool
) -> None:
    """Google leaves a date with a name where it was when its series is moved. Nobody has given it that time."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    mine = {"start": f"{DAY}T06:00", "end": f"{DAY}T06:15"}
    if first:
        h.date(set=mine)
        h.house.now += 60
    set_there(h, who, {"tz": zone, "start": "2027-11-01T21:15", "end": "2027-11-01T21:30"})
    if not first:
        h.house.now += 60
        h.date(set=mine)
    e = h.rest()
    date = e.dates[DAY] or {}
    want = "2027-11-08T14:00" if zone == "Asia/Tokyo" else "2027-11-08T06:00"
    assert date["start"] == want
    assert date["title"] == "#1 Its" or rewrites == "reported"  # Google's own apps begin with an empty date there


@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_text_written_with_loose_accents_is_not_written_again(tmp_path: Path, who: str, rewrites: str) -> None:
    """é as one sign and as two are the same place: written along with a new title it would go over what somebody made
    of the place just before."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    set_there(h, who, {"location": "Kafe\u0301"})
    h.rest()
    h.house.now += 600
    way, sent = h.house.ways[who], []
    give = way.give
    way.give = lambda request: (sent.append(request), give(request))[1]
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    e = h.rest()
    assert (e.title, e.location) == ("#1 Ours", "Kaf\u00e9")
    writes = [x.content for x in sent if x.method in ("PUT", "PATCH")]
    assert writes and (who == "apple" or not any(b'"location":' in x for x in writes))


def test_a_date_of_a_series_we_moved_gets_no_place_as_it_had_none(tmp_path: Path) -> None:
    """Outlook has emptied the date. That it has no place then is as we meant it, but proves nothing: its title and its
    time were not taken away by that."""
    h = Home(tmp_path, "kept")
    h.say("events", "wall.1", set={**WEEKLY, "location": "Hall"})
    h.date(set={"title": "#1 Its", "location": "", "start": f"{DAY}T09:30", "end": f"{DAY}T10:00"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T07:15", "end": "2027-11-01T07:30"})
    between(h, "outlook", {2: lambda: h.change_date("outlook", {"location": ""})})
    e = h.rest()
    date = e.dates[DAY] or {}
    assert (date["title"], date["location"], date["start"]) == ("#1 Its", "", f"{DAY}T09:30")


@pytest.mark.parametrize("who", ["google", "wall"])
@pytest.mark.parametrize("mover", ["google", "wall"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_that_we_once_took_out_is_cancelled_in_the_series_as_it_is_now(
    tmp_path: Path, rewrites: str, mover: str, who: str
) -> None:
    """We cancelled its exception in Google with the end of the series. The series has the date again since, at another
    time and without that exception, so a cancel of it now is somebody's own."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, "rrule": "FREQ=WEEKLY;UNTIL=20271206T225959Z"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"rrule": SHORT})
    h.rest()
    h.house.now += 600
    longer = {"start": "2027-11-01T09:00", "end": "2027-11-01T09:30"}
    if mover == "wall":
        h.say("events", "wall.1", set={**longer, "rrule": WEEKLY["rrule"]})
    else:
        set_there(h, "google", {**longer, "tz": "Europe/Oslo", "rule": WEEKLY["rrule"]})
    h.rest()
    h.house.now += 600
    if who == "wall":
        h.say("overrides", f"wall.1@{LATER}", set={"cancelled": True})
    else:
        p, e = h.house.people["google"], h.event("google")
        p.told([e.id], lambda: p.cancel(e, LATER))
    h.house.now += 60
    h.rest()
    h.house.now += 600
    set_there(h, "google", {"location": "Club"})
    e = h.rest()
    assert LATER in e.dates and e.dates[LATER] is None


@pytest.mark.parametrize("ours", ["title", "start"])
@pytest.mark.parametrize("rewrites", ["moved", "local"])  # the others drop all dates then, which tells nothing
def test_a_cancelled_date_is_put_back_and_the_series_moved_while_we_write(
    tmp_path: Path, rewrites: str, ours: str
) -> None:
    """What the date shows then is what we once wrote on it, but it was cancelled when we began."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its", "start": "2027-11-08T20:00", "end": "2027-11-08T21:00"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later", "location": "There"})
    h.rest()
    h.house.now += 600
    h.cancel_date("google")
    h.rest()
    h.house.now += 600
    if ours == "title":
        h.say("events", "wall.1", set={"title": "#1 Ours"})
        h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later on"})
    else:
        h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"})
    p = h.house.people["google"]
    moved = {"tz": "Europe/Oslo", "rule": WEEKLY["rrule"], "start": "2027-11-01T09:00", "end": "2027-11-01T09:30"}

    def back() -> None:
        e = h.event("google")
        p.told([e.id], lambda: p.uncancel(e, DAY))
        h.house.now += 5
        set_there(h, "google", moved)

    does: dict[int, Callable[[], None]] = {2: back}
    between(h, "google", does)
    e = h.rest()
    assert 2 not in does
    assert e.dates.get(DAY, {}) is not None


@pytest.mark.parametrize("nth", [2, 3])
@pytest.mark.parametrize("ours", ["title", "start"])
@pytest.mark.parametrize("rewrites", [x for w, x in SERVICES if w == "outlook"])
def test_a_date_in_outlook_is_put_back_to_the_time_of_its_series_while_we_write(
    tmp_path: Path, rewrites: str, ours: str, nth: int
) -> None:
    """A change of a text moves no date there, so this is what somebody wants."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"location": "Its", "start": "2027-11-08T20:00", "end": "2027-11-08T21:00"})
    h.say("overrides", f"wall.1@{LATER}", set={"location": "There"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours", "notes": "Ours"})
    if ours == "start":
        h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"})
    done = []

    def back() -> None:
        e = h.event("outlook")
        if ours == "start" and DAY not in e.dates:
            return
        at = {"start": f"{DAY}T{e.start[11:]}", "end": f"{DAY}T{e.end[11:]}"}
        h.change_date("outlook", at)
        done.append(at)

    between(h, "outlook", {nth: back})
    e = h.rest()
    if done:
        assert e.dates[DAY].get("start", done[0]["start"]) == done[0]["start"]
        assert e.dates[DAY]["location"] == "Its"


@pytest.mark.parametrize("nth", [2, 3])
@pytest.mark.parametrize("new", [True, False])
def test_somebody_saves_a_date_in_outlook_before_we_have_written_what_it_is_to_have(
    tmp_path: Path, new: bool, nth: int
) -> None:
    """The dates before it are written: that does not say that this one was, and that they took it away."""
    h = Home(tmp_path, "")
    h.say("events", "wall.1", set=WEEKLY)
    if not new:
        h.rest()
        h.house.now += 600
        h.say("events", "wall.1", set={"location": "Here"})
    h.say("overrides", f"wall.1@{DAY}", set={"cancelled": True})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later"})
    h.say("events", "wall.2", set=WEEKLY | {"title": "#2 Another"})
    does: dict[int, Callable[[], None]] = {}

    def saved() -> None:
        p = h.house.people["outlook"]
        e = next(e for e in p.all().values() if e.title.startswith("#1"))
        p.told([e.id], lambda: p.change_date(e, LATER, e.dates.get(LATER) or fs.on_that(e, LATER)))

    does[nth] = saved
    between(h, "outlook", does)
    h.house.settle()
    h.house.check()
    assert not does
    e = fs.read_hub(h.house.store, "wall.1")
    assert e.dates[DAY] is None
    assert e.dates[LATER]["title"] == "#1 Later"


@pytest.mark.parametrize("field", ["title", "location", "notes"])
@pytest.mark.parametrize("nth", [2, 3])
@pytest.mark.parametrize("skew", [-90.0, 0.0])
def test_a_text_is_changed_in_google_after_ours_arrived_and_before_we_are_done(
    tmp_path: Path, skew: float, nth: int, field: str
) -> None:
    """Ours was there, so theirs is the newer one, whatever the two clocks say."""
    h = Home(tmp_path, "reported")
    h.house.google.skew = skew
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its", "location": "Its", "notes": "Its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={field: "#1 Ours"})
    does: dict[int, Callable[[], None]] = {nth: lambda: h.change("google", {field: "#1 Theirs"})}
    between(h, "google", does)
    h.house.safely(h.house.step, "google")
    e = h.rest()
    if does:
        pytest.skip("it takes fewer writes")
    assert getattr(e, field) == "#1 Theirs"


@pytest.mark.parametrize("read", [False, True])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_date_that_was_asleep_is_cancelled_there(tmp_path: Path, who: str, rewrites: str, read: bool) -> None:
    """It had a name here when its series got too short for it. The series is made longer there, and shows the date
    without that name: nobody gave it one since, so there is nothing for the cancel to lose to."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.say("events", "wall.1", set={"rrule": SHORT})
    h.rest()
    h.house.now += 600
    longer = rule_there(h, who, "20271122")
    set_there(h, who, longer)
    h.house.now += 60
    if read:  # we have read the longer series, and the cancel comes just before we give the date its name again
        between(h, who, {1: lambda: h.cancel_date(who)})
    else:
        h.cancel_date(who)
    e = h.rest()
    assert e.dates[DAY] is None


@pytest.mark.parametrize("nth", [1, 2, 4])
def test_somebody_makes_a_series_in_outlook_a_single_event_while_we_bring_a_date_back(tmp_path: Path, nth: int) -> None:
    """We make it one ourselves for a moment, but it is a series again before its dates are written. (Before
    the third write it is one already, and nobody can tell.)"""
    h = Home(tmp_path, "")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.date(set={"cancelled": None, "title": "#1 Its"})
    e = h.event("outlook")
    once = {"start": "2027-12-24T15:00", "end": "2027-12-24T16:00", "tz": e.tz, "rule": ""}
    does: dict[int, Callable[[], None]] = {nth: lambda: set_there(h, "outlook", once)}
    between(h, "outlook", does)
    e = h.rest()
    assert not does
    assert (e.start, e.rule) == ("2027-12-24T15:00", "")


@pytest.mark.parametrize("field", ["title", "location", "notes"])
@pytest.mark.parametrize("theirs_first", [True, False])
@pytest.mark.parametrize("other", ["wall", "apple"])
def test_a_date_is_changed_here_and_its_series_is_moved_in_outlook(
    tmp_path: Path, other: str, theirs_first: bool, field: str
) -> None:
    """Outlook forgets what the dates had when somebody moves their series: that person said nothing of this one, and
    did not know of the edit."""
    h = Home(tmp_path, "")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its", "start": f"{DAY}T20:00", "end": f"{DAY}T21:00"})
    h.rest()
    h.house.now += 600
    moved = {"start": "2027-11-01T09:00", "end": "2027-11-01T09:30", "tz": h.event("outlook").tz, "rule": "x"}
    if theirs_first:
        set_there(h, "outlook", moved)
        h.house.now += 60
    if other == "wall":
        h.date(set={field: "#1 New"})
    else:
        h.change_date("apple", {field: "#1 New"})
        h.house.now += 60
        h.house.safely(h.house.step, "apple")
    if not theirs_first:
        h.house.now += 60
        set_there(h, "outlook", moved)
    e = h.rest()
    assert e.start == "2027-11-01T09:00"
    assert (e.dates[DAY] or {})[field] == "#1 New"


@pytest.mark.parametrize(
    ("start", "end"), [("2027-03-28T02:30", "2027-03-28T03:00"), ("2027-03-28T01:15", "2027-03-28T02:15")]
)
def test_a_date_is_changed_in_outlook_and_no_other_shows_when_its_series_is(
    tmp_path: Path, start: str, end: str
) -> None:
    """The first date begins in the hour the clocks skip, so it shows another time than the series has."""
    h = Home(tmp_path, "")
    p = h.house.people["outlook"]
    p.told([], lambda: p.create(fs.Ev("", "#1 Party", "", "", "2027-03-29T02:30", "2027-03-29T03:00", "Europe/Oslo")))
    e = h.rest()
    pattern = {"type": "relativeMonthly", "interval": 1, "daysOfWeek": ["sunday"], "index": "last"}
    span = {"type": "endDate", "startDate": "2027-03-28", "endDate": "2027-04-27"}
    p.m.graph = lambda _: {"pattern": pattern, "range": span}
    p.r.random = lambda: 0.5
    zone = h.event("outlook").tz
    set_there(h, "outlook", {"start": start, "end": end, "tz": zone, "rule": "new"})
    e = h.rest()
    assert (e.start, e.end) == (start, end)
    h.change_date("outlook", {"start": "2027-04-25T20:00", "end": "2027-04-25T22:00"}, "2027-04-25")
    e = h.rest()
    assert (e.start, e.end) == (start, end)


@pytest.mark.parametrize("who", ["google", "outlook"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_wakes_that_we_wrote_as_the_last_thing_before_its_series_was_cut(
    tmp_path: Path, rewrites: str, who: str
) -> None:
    """What we remember of our last write is of that write alone: the cancel that it differs from now is ours too."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    set_there(h, who, rule_there(h, who, "20271102"))
    h.rest()
    h.house.now += 600
    set_there(h, who, rule_there(h, who, "20271122"))
    e = h.rest()
    assert (e.dates[DAY] or {}).get("title") == "#1 Its"


@pytest.mark.parametrize("does", ["title", "time", "cancel"])
@pytest.mark.parametrize("mine", [False, True])
def test_a_date_that_google_emptied_is_changed_while_we_write_the_one_before(
    tmp_path: Path, mine: bool, does: str
) -> None:
    """We move the series, and Google shows its dates without what they had. We have read them all, and give them back
    one by one: before we come to the second, somebody does something to it."""
    h = Home(tmp_path, "reported")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 First"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Its"} if mine else {"location": "Club"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T10:00", "end": "2027-11-01T10:30"})
    p = h.house.people["google"]
    act: dict[str, Callable[[], None]] = {
        "title": lambda: h.change_date("google", {"title": "#1 New"}, LATER),
        "time": lambda: h.change_date("google", {"start": f"{LATER}T20:00", "end": f"{LATER}T21:00"}, LATER),
        "cancel": lambda: p.told([h.event("google").id], lambda: p.cancel(h.event("google"), LATER)),
    }
    between(h, "google", {2: act[does]})
    e = h.rest()
    got = e.dates[LATER]
    if does == "cancel":
        assert got is None
    elif does == "title":
        assert (got or {}).get("title") == "#1 New"
    else:
        assert (got or {}).get("start") == f"{LATER}T20:00"


def test_a_date_that_outlook_emptied_gets_a_name_and_a_copy_of_the_notes(tmp_path: Path) -> None:
    """We move the series, which empties its dates in Outlook. Before we give a date back what it had, somebody names it
    there: the app saves the notes of the series with it, without the empty line. Nobody took away its own."""
    h = Home(tmp_path, "")
    h.say("events", "wall.1", set=WEEKLY | {"notes": "One\n\nTwo"})
    h.say("overrides", f"wall.1@{DAY}", set={"title": "#1 First"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Its", "notes": "Its own"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T10:00", "end": "2027-11-01T10:30"})
    p, done = h.house.people["outlook"], []
    give = h.house.ways["outlook"].give

    def amid(request: Any) -> Any:
        e = h.event("outlook")
        if request.method == "PATCH" and e.start[11:] == "10:00" and not e.dates.get(LATER) and not done:
            done.append(1)
            now = fs.on_that(e, LATER) | {"title": "#1 New", "notes": "One\nTwo"}
            p.told([e.id], lambda: p.change_date(e, LATER, now))
        return give(request)

    h.house.ways["outlook"].give = amid
    e = h.rest()
    assert done
    assert (e.dates[LATER]["title"], e.dates[LATER]["notes"]) == ("#1 New", "Its own")


@pytest.mark.parametrize(
    "fields",
    [
        {"rule": "FREQ=DAILY;UNTIL=20270402T215959Z"},
        {"rule": "FREQ=DAILY;COUNT=6"},
        {"rule": "FREQ=DAILY;INTERVAL=1;COUNT=6", "title": "#1 Theirs"},
        {"end": "2027-03-27T04:00"},
    ],
)
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_the_date_that_only_a_skipped_time_needs_is_cancelled_by_nobody(
    tmp_path: Path, rewrites: str, fields: dict[str, str]
) -> None:
    """The clocks skip its first time, so in Google it begins a day earlier, with that day left out. Somebody gives it
    another end there: the day that we left out is not one that they cancelled."""
    h = Home(tmp_path, rewrites)
    first = {**AT, "start": "2027-03-28T02:30", "end": "2027-03-28T03:00"}
    h.say("events", "wall.1", set={**WEEKLY, **first, "rrule": "FREQ=DAILY;UNTIL=20270406T215959Z"})
    h.rest()
    h.house.now += 600
    e = h.event("google")
    assert e.start == "2027-03-27T02:30" and e.dates == {"2027-03-27": None}
    set_there(h, "google", {"start": e.start, "end": e.end, "tz": e.tz, "rule": e.rule, "until": "kept", **fields})
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.1")
    assert e.start == "2027-03-28T02:30" and not e.dates
    if "rule" in fields:
        assert sorted(e.spans())[-1] == ("2027-04-02" if "UNTIL" in fields["rule"] else "2027-04-01")
    assert not any(e.dates for who in ("outlook", "apple") for e in [h.event(who)])


@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_a_date_is_cancelled_before_our_move_and_the_series_renamed_after_it(tmp_path: Path, rewrites: str) -> None:
    """The name must not hide that the cancel came before the move: we know when our own write arrived."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later", "start": f"{LATER}T09:30", "end": f"{LATER}T10:00"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"})
    between(
        h,
        "google",
        {1: lambda: h.cancel_date("google"), 2: lambda: set_there(h, "google", {"title": "#1 Theirs"})},
    )
    e = h.rest()
    assert e.title == "#1 Theirs" and DAY in e.dates and e.dates[DAY] is None


@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_no_date_is_cancelled_here_that_no_reading_shows_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, who: str
) -> None:
    """Whatever goes wrong in the merge: what a calendar says comes in here through one gate."""
    h = Home(tmp_path, "kept")
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    merge, wrong = sync.merge, []

    def guesses(*args: Any) -> Any:
        wrong.append(1)
        return merge(*args) | {f"o:{DAY}": {"cancelled": True}}

    monkeypatch.setattr(sync, "merge", guesses)
    set_there(h, who, {"location": "Club"})
    h.house.settle()
    monkeypatch.undo()
    e = h.rest()
    assert wrong and e.location == "Club" and not e.dates
    p, there = h.house.people[who], h.event(who)
    p.told([there.id], lambda: p.cancel(there, DAY))
    assert h.rest().dates == {DAY: None}


@pytest.mark.parametrize("mover", ["wall", "google"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_put_back_stays_when_the_series_goes_back_to_the_time_at_which_it_was_cancelled(
    tmp_path: Path, rewrites: str, mover: str
) -> None:
    """Google may still have the cancelled exception of that time, and it counts again then."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.cancel_date("google")
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T20:00", "end": "2027-11-01T20:30"})
    assert h.rest().dates == {DAY: None}
    h.house.now += 600
    h.date(set={"cancelled": None})
    assert None not in h.rest().dates.values()
    h.house.now += 600
    back = {k: AT[k] for k in ("start", "end")}
    if mover == "wall":
        h.say("events", "wall.1", set=back)
    else:
        set_there(h, "google", {**back, "tz": "Europe/Oslo", "rule": h.event("google").rule})
    e = h.rest()
    assert e.start == AT["start"] and None not in e.dates.values()
    assert None not in h.event("google").dates.values()


@pytest.mark.parametrize("nth", [1, 2])
def test_a_date_put_back_here_that_outlook_does_not_take_is_not_cancelled_again(tmp_path: Path, nth: int) -> None:
    """To bring it back takes several writes. In between somebody makes the series a daily one, and then another date
    does not fit any more, so Outlook refuses all of it. That the date is still cancelled there is old, and nobody's
    word about the edit that put it back here."""
    h = Home(tmp_path, "kept")
    h.house.people["outlook"].o.drops_dates = False
    h.say("events", "wall.1", set=WEEKLY)
    h.say("overrides", f"wall.1@{LATER}", set={"start": "2027-11-17T20:00", "end": "2027-11-17T21:00"})
    h.date(set={"cancelled": True})
    h.rest()
    h.house.now += 600

    def daily() -> None:
        p, e = h.house.people["outlook"], h.event("outlook")
        span = {"type": "endDate", "startDate": "2027-11-01", "endDate": "2027-11-22"}
        p.m.graph = lambda start: {"pattern": {"type": "daily", "interval": 1}, "range": span}
        p.r = random.Random(1)
        put = {"start": "2027-11-01T03:00", "end": "2027-11-01T03:30", "tz": e.tz, "rule": "new"}
        p.told([e.id], lambda: p.change(e, put))

    h.date(set={"cancelled": None, "location": "Club", "start": f"{DAY}T20:00", "end": f"{DAY}T20:15"})
    between(h, "outlook", {nth: daily})
    h.house.settle()
    for title in ("#1 Theirs", "#1 Others"):  # each time it is read once more
        h.house.now += 4000
        set_there(h, "outlook", {"title": title})
        h.house.settle()
        assert fs.read_hub(h.house.store, "wall.1").title == title
    e = fs.read_hub(h.house.store, "wall.1")
    assert (e.dates.get(DAY) or {}).get("location") == "Club"
    h.date(set={"cancelled": True})  # and a cancel of it here still holds
    for _ in range(3):
        h.house.settle()
        h.house.now += 4000
    assert fs.read_hub(h.house.store, "wall.1").dates[DAY] is None


@pytest.mark.parametrize("own", ["cancelled", "named"])
@pytest.mark.parametrize(("until", "day"), [("20271115", "2027-11-16"), ("20271114", "2027-11-16")])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_what_is_left_of_a_date_after_the_end_is_not_for_the_date_beside_it(
    tmp_path: Path, rewrites: str, until: str, day: str, own: str
) -> None:
    """01:15 in Tokyo is the day before in UTC, and 09:00 is not."""
    h = Home(tmp_path, rewrites)
    at = {"start": "2027-11-11T01:15", "end": "2027-11-11T01:30", "tz": "Asia/Tokyo", "all_day": False}
    h.say("events", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=DAILY;UNTIL=20271129T145959Z", **at})
    h.say("overrides", f"wall.1@{day}", set={"cancelled": True} if own == "cancelled" else {"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"rrule": f"FREQ=DAILY;UNTIL={until}T145959Z"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-11T09:00", "end": "2027-11-11T09:15"})
    assert not h.rest().dates


@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize("own", ["named", "named once", "never"])
@pytest.mark.parametrize("stamps", ["earlier", "later"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_is_cancelled_in_google_just_before_our_new_end_of_its_series(
    tmp_path: Path, rewrites: str, stamps: str, own: str, moved: bool
) -> None:
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set=WEEKLY)
    if own != "never":
        h.date(set={"title": "#1 Its"})
        h.rest()
    if own == "named once":
        h.date(delete=True)
    h.rest()
    h.house.now += 600
    if moved:
        e = h.event("google")
        at = {"start": "2027-11-01T15:00", "end": "2027-11-01T16:00"}
        set_there(h, "google", {**at, "tz": e.tz, "rule": e.rule})
        h.rest()
        h.house.now += 600
    h.say("events", "wall.1", set={"rrule": "FREQ=WEEKLY;UNTIL=20271115T225959Z"})
    does: dict[int, Callable[[], None]] = {1: lambda: h.cancel_date("google")}
    between(h, "google", does)
    e = h.rest()
    assert not does and DAY in e.dates and e.dates[DAY] is None


@pytest.mark.parametrize("cancelled", [0, 1, 2])
@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_what_google_cancels_for_another_length_is_cancelled_by_nobody(
    tmp_path: Path, rewrites: str, stamps: str, cancelled: int
) -> None:
    """It may write the exceptions one by one, each a little older than the next and than their series, and bring back
    those that were cancelled."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set=WEEKLY)
    days = {day: None if n < cancelled else "#1 Its" for n, day in enumerate(("2027-11-22", LATER, DAY))}
    for day, title in days.items():
        h.say("overrides", f"wall.1@{day}", set={"title": title} if title else {"cancelled": True})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": WEEKLY["start"], "end": "2027-11-01T19:45"})
    assert {d: x and x.get("title") for d, x in h.rest().dates.items()} == days


@pytest.mark.parametrize(
    ("rewrites", "start"),
    [("moved", "2027-11-01T07:00"), ("local", "2027-11-01T07:00"), ("moved", "2027-11-02T00:15")],
)
@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
def test_a_date_gets_a_name_in_google_just_before_we_move_its_series(
    tmp_path: Path, rewrites: str, stamps: str, start: str
) -> None:
    """Google takes the date along, and a copy of the old hours with it. Nobody gave it those."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": start, "end": start[:11] + ("08:00" if "T07" in start else "01:15")})
    does: dict[int, Callable[[], None]] = {1: lambda: h.change_date("google", {"title": "#1 Theirs"})}
    between(h, "google", does)
    e = h.rest()
    assert not does
    (own,) = e.dates.values()
    assert own["title"] == "#1 Theirs" and own["start"][11:] == start[11:]


@pytest.mark.parametrize("fields", [{}, {"title": "#1 Theirs"}])
@pytest.mark.parametrize("all_day", [False, True])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_is_saved_in_google_just_before_its_series_gets_longer(
    tmp_path: Path, rewrites: str, all_day: bool, fields: dict[str, Any]
) -> None:
    h = Home(tmp_path, rewrites)
    day = {"start": "2027-11-01", "end": "2027-11-02", "all_day": True, "rrule": "FREQ=WEEKLY;UNTIL=20271122"}
    h.say("events", "wall.1", set={**WEEKLY, **(day if all_day else {})})
    h.rest()
    h.house.now += 600
    h.say(
        "events", "wall.1", set={"start": "2027-11-01", "end": "2027-11-03"} if all_day else {"end": "2027-11-01T19:45"}
    )
    does: dict[int, Callable[[], None]] = {1: lambda: h.change_date("google", fields)}
    between(h, "google", does)
    e = h.rest()
    assert not does
    own = e.dates.get(DAY) or {"end": None, "title": "#1 Dinner"}
    assert own["end"] in (None, "2027-11-10" if all_day else f"{DAY}T19:45")
    if rewrites != "reported":  # which undoes it, and nothing there tells what it was (docs/family-google.md, 4)
        assert not fields or own["title"] == "#1 Theirs"


@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_a_date_is_given_the_hour_that_its_series_gets_here(tmp_path: Path, who: str) -> None:
    """Then somebody moves the series once more: the date stays at the hour that it was given."""
    h = Home(tmp_path, "kept")
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.change_date(who, {"start": f"{DAY}T19:00", "end": f"{DAY}T20:00"})
    h.say("events", "wall.1", set={"start": "2027-11-01T19:00", "end": "2027-11-01T20:00"})
    h.house.settle()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T07:00", "end": "2027-11-01T08:00"})
    e = h.rest()
    assert (e.dates[DAY] or {})["start"] == f"{DAY}T19:00" and e.start == "2027-11-01T07:00"


@pytest.mark.parametrize("other", [False, True])
@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_the_date_beside_the_one_that_was_cancelled_just_before_our_move_is_not(
    tmp_path: Path, rewrites: str, stamps: str, other: bool
) -> None:
    """09:00 in Oslo is moved to 00:15, which is the day before in UTC: Google can take a cancelled date along to the
    next one. Where nothing shows which was meant, both stay."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    at = {"start": "2027-11-08T09:00", "end": "2027-11-08T10:00", "tz": "Europe/Oslo", "all_day": False}
    h.say("events", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=DAILY;COUNT=7", **at})
    if other:
        h.say("overrides", "wall.1@2027-11-13", set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-08T00:15", "end": "2027-11-08T01:15"})
    does: dict[int, Callable[[], None]] = {1: lambda: h.cancel_date("google")}
    between(h, "google", does)
    with contextlib.suppress(fs.Broken):  # that cancel itself may be lost (docs/family-google.md, 1 and 3)
        h.rest()
    assert not does
    gone = {d for d, x in fs.read_hub(h.house.store, "wall.1").dates.items() if x is None}
    assert gone - {DAY} == ({"2027-11-13"} if other else set())


@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_is_put_back_in_google_with_a_name_that_its_series_once_had(tmp_path: Path, rewrites: str) -> None:
    """While we change the length of the series, which has been renamed since."""
    h = Home(tmp_path, rewrites, stamps="same")
    h.say("events", "wall.1", set={**WEEKLY, "title": "#1 Once"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    h.rest()
    h.house.now += 600
    h.date(set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"end": "2027-11-01T19:45"})
    p = h.house.people["google"]

    def back() -> None:
        e = h.event("google")
        p.told([e.id], lambda: p.uncancel(e, DAY))
        h.house.now += 1
        h.change_date("google", {"title": "#1 Once"})
        h.house.now += 1
        h.change("google", {"location": ""})  # saved, and nothing changed: now it is newer than the date

    does: dict[int, Callable[[], None]] = {2: back}
    between(h, "google", does)
    e = h.rest()
    assert not does and (e.dates[DAY] or {})["title"] == "#1 Once"


@pytest.mark.parametrize(("rewrites", "zone"), [(x, False) for _, x in GOOGLE] + [("moved", True), ("local", True)])
def test_a_date_is_put_back_in_google_as_we_put_it_back(tmp_path: Path, rewrites: str, zone: bool) -> None:
    """Its series had been without it, and here it had lost its name since. There it has the name that we once gave it:
    that is what they put back. Its hour is the one that the series had until then, and goes with the series."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.rest()
    again = rule_there(h, "google", "20271122")
    h.say("events", "wall.1", set={"rrule": SHORT})
    h.date(delete=True)
    h.rest()
    h.house.now += 600
    set_there(h, "google", again | {"tz": "Europe/London"} if zone else again)
    p = h.house.people["google"]

    def back() -> None:
        e = h.event("google")
        assert e.dates[DAY] is None
        p.told([e.id], lambda: p.uncancel(e, DAY))

    way = h.house.ways["google"]
    give, does = way.give, [back]

    def amid(request: Any) -> Any:
        if request.method == "PATCH" and does and b'"confirmed"' in request.content:
            h.house.now += 5
            does.pop()()
            h.house.now += 1
        return give(request)

    way.give = amid
    h.house.settle()
    assert not does
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event("google")):
        assert (x.dates[DAY] or {})["title"] == "#1 Its"


@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_a_date_is_named_in_google_before_our_move_and_gets_an_hour_after_it(tmp_path: Path, rewrites: str) -> None:
    """Google can leave the first at the old time of the series. The second is not all that they said."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"notes": "its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"})
    hour = {"start": f"{DAY}T20:00", "end": f"{DAY}T20:30"}
    does: dict[int, Callable[[], None]] = {
        1: lambda: h.change_date("google", {"title": "#1 Theirs", "location": "Hall"}),
        2: lambda: h.change_date("google", hour),
    }
    between(h, "google", does)
    e = h.rest()
    assert not does
    own = e.dates[DAY] or {}
    assert own == {**own, **hour, "title": "#1 Theirs", "location": "Hall", "notes": "its"}


@pytest.mark.parametrize("changed", ["hours", "longer", "whole days", "notes"])
@pytest.mark.parametrize("sibling", [False, True])
@pytest.mark.parametrize("renamed", [False, True])
@pytest.mark.parametrize("stamps", ["earlier", "later"])
@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_what_a_date_only_copied_of_its_series_goes_with_it(
    tmp_path: Path, rewrites: str, stamps: str, renamed: bool, sibling: bool, changed: str
) -> None:
    """One rule for each field: what shows just what the series said until our change is nobody's. It counts for nothing
    which Google says is the newer, whether another date is cancelled, or whether the series is changed once more."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set={**WEEKLY, "notes": "first"})
    if sibling:
        h.say("overrides", f"wall.1@{LATER}", set={"cancelled": True})
    h.rest()
    h.house.now += 600
    new: dict[str, Any] = {
        "hours": {"start": "2027-11-01T07:00", "end": "2027-11-01T08:00"},
        "longer": {"end": "2027-11-01T21:45"},
        "whole days": {"start": "2027-11-01", "end": "2027-11-02", "all_day": True, "rrule": "FREQ=WEEKLY"},
        "notes": {"notes": "second"},
    }[changed]
    h.say("events", "wall.1", set=new)
    does: dict[int, Callable[[], None]] = {1: lambda: h.change_date("google", {"location": "Hall"})}
    if renamed:
        does[2] = lambda: h.change("google", {"title": "#1 Theirs"})
    between(h, "google", does)
    e = h.rest()
    own, s = e.dates[DAY], h.house.store.get("events", "wall.1")
    assert 1 not in does and own is not None and own["location"] == "Hall"
    start, end = fs.on_date(s["start"], s["end"], DAY)
    assert own.get("start", start) == start and own.get("end", end) == end and own["notes"] == s["notes"]


@pytest.mark.parametrize("nth", range(1, 7))
@pytest.mark.parametrize("new", [{"end": "2027-11-01T19:45"}, {"start": "2027-11-01T07:00", "end": "2027-11-01T08:00"}])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_search_that_lags_behind_shows_no_cancel_as_a_persons(
    tmp_path: Path, rewrites: str, new: dict[str, str], nth: int
) -> None:
    """What was changed since our write is asked for. What is missing in an old answer is not older than that."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": WEEKLY["start"], **new})
    fake, n = h.house.google, 0
    listed = fake._list

    def late(cal: Any, params: dict[str, str], types: list[str]) -> Any:
        nonlocal n
        n += "iCalUID" in params
        fake.lists_lag = int("iCalUID" in params and n == nth)
        return listed(cal, params, types)

    fake._list = late
    assert (h.rest().dates[DAY] or {})["title"] == "#1 Its"


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("stamps", ["earlier", "later"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_the_series_gets_new_notes_as_we_put_a_date_right_that_somebody_had_changed(
    tmp_path: Path, rewrites: str, stamps: str, own: bool
) -> None:
    """The date has the notes that we had for the series, as part of what a person said of it: they are not its own."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set={**WEEKLY, "notes": "Old", "location": "Town"})
    if own:
        h.date(set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"notes": "New"})
    does: dict[int, Callable[[], None]] = {
        1: lambda: h.change_date("google", {"location": "Hall"}),  # the next write is that of the date
        2 if own else 3: lambda: h.change("google", {"notes": "Theirs"}),
    }
    between(h, "google", does)
    e = h.rest()
    s = h.house.store.get("events", "wall.1")
    there = e.dates[DAY]
    assert s["notes"] == ("New" if does else "Theirs")  # where Google gives a date of its own the new notes as well
    assert there and (there["location"], there["notes"]) == ("Hall", s["notes"])
    assert there["title"] == ("#1 Its" if own else s["title"])


@pytest.mark.parametrize("stamps", ["earlier", "later"])
@pytest.mark.parametrize("nth", [1, 2])
@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_a_date_gets_in_google_what_its_series_had_until_now(
    tmp_path: Path, rewrites: str, nth: int, stamps: str
) -> None:
    """It had a place of its own, and somebody takes that away: no copy of the series, which had none until we changed
    it, for nothing else of the date is gone. (Where Google writes the new place over it, none can know.)"""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set={**WEEKLY, "location": "", "notes": "Old"})
    h.date(set={"title": "#1 Its", "location": "Hall"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"location": "Town", "notes": "New"})
    does: dict[int, Callable[[], None]] = {nth: lambda: h.change_date("google", {"location": ""})}
    between(h, "google", does)
    own = h.rest().dates[DAY]
    assert own and own["title"] == "#1 Its" and own["location"] == ("Hall" if does else "")


@pytest.mark.parametrize("what", ["a name", "a cancel"])
@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_is_changed_in_google_just_before_its_series_goes_to_other_days_at_the_same_hour(
    tmp_path: Path, rewrites: str, stamps: str, what: str
) -> None:
    """The series has the time of that date after the move as well. Google may cancel a changed one: nobody did that."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    at = {"start": "2027-11-03T18:00", "end": "2027-11-03T19:00", "tz": "Europe/Oslo", "all_day": False}
    h.say("events", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;BYDAY=WE,FR,SA;COUNT=9", **at})
    h.rest()
    h.house.now += 600
    new = {"start": "2027-11-02T18:00", "end": "2027-11-02T19:00", "rrule": "FREQ=WEEKLY;BYDAY=TU,TH,FR;COUNT=9"}
    h.say("events", "wall.1", set=new)
    day = "2027-11-12"

    def edit() -> None:
        p, e = h.house.people["google"], h.event("google")
        p.told([e.id], lambda: p.cancel(e, day) if what == "a cancel" else p.change_date(e, day, named(e)))

    def named(e: Any) -> dict[str, Any]:
        return {**fs.on_that(e, day), "title": "#1 Its"}

    does: dict[int, Callable[[], None]] = {1: edit}
    between(h, "google", does)
    with contextlib.suppress(fs.Broken):  # what was said in that instant may be lost (docs/family-google.md, 1 and 3)
        h.rest()
    dates = fs.read_hub(h.house.store, "wall.1").dates
    assert not does and {d for d, x in dates.items() if x is None} <= ({day} if what == "a cancel" else set())


@pytest.mark.parametrize("nth", [1, 2])
@pytest.mark.parametrize("field", ["location", "notes"])
@pytest.mark.parametrize("rewrites", [x for w, x in SERVICES if w == "outlook"])
def test_a_date_gets_its_first_place_as_somebody_in_outlook_gives_it_a_time(
    tmp_path: Path, rewrites: str, field: str, nth: int
) -> None:
    """Our write of the date does not arrive. That it has no place there is as it was: nobody has taken ours away."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, field: "Old"})
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours", field: "New"})
    h.date(set={"title": "#1 Its own", field: "Of the date"})
    does = {nth: lambda: h.change_date("outlook", {"start": f"{DAY}T09:30", "end": f"{DAY}T10:30"})}
    between(h, "outlook", does)
    date = h.rest().dates[DAY] or {}
    assert not does
    assert (date["title"], date[field], date["start"]) == ("#1 Its own", "Of the date", f"{DAY}T09:30")


@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("second", [0.0, 0.007, 0.895])
def test_a_date_is_cancelled_in_google_just_before_its_series_gets_another_end(
    tmp_path: Path, rewrites: str, stamps: str, own: bool, second: float
) -> None:
    """Nothing is moved by that, so Google cancels none: a person did, however short before our write."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set=WEEKLY)
    h.say("overrides", f"wall.1@{LATER}", set={"cancelled": True})
    if own:
        h.date(set={"start": f"{DAY}T09:30", "end": f"{DAY}T10:30"})
    h.rest()
    h.house.now = int(h.house.now) + 600 + second
    h.say("events", "wall.1", set={"rrule": "FREQ=WEEKLY;UNTIL=20280131T225959Z"})
    way, p = h.house.ways["google"], h.house.people["google"]
    does: list[Callable[[], Any]] = [lambda: p.cancel(h.event("google"), DAY)]
    give = way.give

    def amid(request: Any) -> Any:
        if request.method == "PATCH" and does and b'"recurrence"' in request.content:
            does.pop()()  # at the very moment of our write
        return give(request)

    way.give = amid
    h.house.settle()
    assert not does and fs.read_hub(h.house.store, "wall.1").dates[DAY] is None


@pytest.mark.parametrize("nth", range(1, 9))
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_what_we_cancelled_at_the_old_time_is_no_cancel_when_we_were_cut_off(
    tmp_path: Path, rewrites: str, nth: int
) -> None:
    """And the lists that tell what came after the series lag behind: still the mark on it says that these were ours."""
    h = Home(tmp_path, rewrites, stamps="same")
    fake = h.house.google
    lists = fake._list

    def late(cal: Any, params: dict[str, str], types: list[str]) -> Any:
        series = [e for e in cal.events.values() if e.get("recurrence")]
        fake.lists_lag = int("updatedMin" in params and all(e["updated"] < params["updatedMin"] for e in series))
        return lists(cal, params, types)

    fake._list = late  # type: ignore[method-assign]
    h.say("events", "wall.1", set=WEEKLY)
    for day in (DAY, LATER):
        h.say("overrides", f"wall.1@{day}", set={"title": "#1 Its"})
    h.say("overrides", "wall.1@2027-11-22", set={"cancelled": True})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"start": "2027-11-01T10:15", "end": "2027-11-01T11:15"})
    way, n = h.house.ways["google"], 0
    give = way.give

    def cut(request: Any) -> Any:
        nonlocal n
        if request.method == "PATCH":
            n += 1
            if n == nth:
                raise httpx.ConnectError("cut off")
        return give(request)

    way.give = cut
    h.house.step("google")
    h.house.reopen()
    e = h.rest()
    assert e.start == "2027-11-01T10:15"
    dates = fs.read_hub(h.house.store, "wall.1").dates
    assert {d for d, x in dates.items() if x is None} == {"2027-11-22"}
    assert all((dates[d] or {})["title"] == "#1 Its" for d in (DAY, LATER))


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_is_cancelled_in_google_as_we_are_cut_off_from_giving_its_series_another_end(
    tmp_path: Path, rewrites: str, stamps: str, when: str
) -> None:
    """When our write arrived is not known any more, and need not be: Google cancels none for another end."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set=WEEKLY)
    h.say("overrides", f"wall.1@{LATER}", set={"cancelled": True})
    h.date(set={"start": f"{DAY}T09:30", "end": f"{DAY}T10:30"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"rrule": "FREQ=WEEKLY;UNTIL=20280131T225959Z"})
    way, p, sent = h.house.ways["google"], h.house.people["google"], []
    give = way.give

    def cut(request: Any) -> Any:
        if sent:
            raise httpx.ConnectError("cut off")
        if request.method == "PATCH" and b'"recurrence"' in request.content:
            sent.append(request)
            if when == "before":
                p.cancel(h.event("google"), DAY)
        return give(request)

    way.give = cut
    h.house.step("google")
    assert sent
    way.give = give
    h.house.now += 60
    if when == "after":
        p.cancel(h.event("google"), DAY)
    h.house.reopen()
    h.house.settle()
    dates = fs.read_hub(h.house.store, "wall.1").dates
    assert [d for d, x in dates.items() if x is None] == [DAY, LATER]


@pytest.mark.parametrize("stamps", ["same", "later"])
def test_a_date_is_cancelled_in_google_once_we_have_seen_it_alive_after_our_change_of_its_series(
    tmp_path: Path, stamps: str
) -> None:
    """What Google cancels for another length it cancels with our write. So this was a person, though it is the very
    exception that it might have cancelled."""
    h = Home(tmp_path, "local", stamps=stamps)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.date(delete=True)
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"end": "2027-11-01T18:15"})
    way, p, does = h.house.ways["google"], h.house.people["google"], [1]
    give = way.give

    def amid(request: Any) -> Any:
        if (
            request.method == "PATCH"
            and does
            and b'"recurrence"' not in request.content
            and "_2027" in str(request.url)
        ):
            does.clear()  # as we give the date its new length
            p.cancel(h.event("google"), DAY)
        return give(request)

    way.give = amid
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.1")
    assert not does and e.dates[DAY] is None and e.end == "2027-11-01T18:15"


@pytest.mark.parametrize("hours", [{}, {"start": f"{DAY}T07:30", "end": f"{DAY}T08:30"}], ids=["", "own hours"])
@pytest.mark.parametrize("more", [AT, {"start": "2027-11-01T20:00", "end": "2027-11-01T21:00"}], ids=["", "and moves"])
@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_somebody_renames_a_series_in_google_that_leaves_its_dates_as_they_were(
    tmp_path: Path, rewrites: str, more: dict[str, str], hours: dict[str, str]
) -> None:
    """Nobody gave the changed date the old name of its series: it goes along, also there, and also when somebody
    changes something else of the date a minute later, before we have read either."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"location": "Hall", **hours})
    h.rest()
    h.house.now += 600
    h.change("google", {"title": "#1 Theirs", "tz": "Europe/Oslo", "rule": h.event("google").rule} | more)
    e = h.rest()
    for x in (e, h.event("google"), h.event("outlook"), h.event("apple")):
        assert x.title == "#1 Theirs" and (x.dates[DAY] or {})["title"] == "#1 Theirs"
        assert (x.dates[DAY] or {})["location"] == "Hall"
    h.house.now += 600
    h.change("google", {"title": "#1 Third"})
    h.house.now += 60
    p, e = h.house.people["google"], h.event("google")
    p.change_date(e, DAY, e.dates[DAY] | {"title": "#1 Theirs", "location": "Club"})
    h.house.settle()
    date = fs.read_hub(h.house.store, "wall.1").dates[DAY] or {}
    assert (date["title"], date["location"]) == ("#1 Third", "Club")


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("asked", ["read again", "not read again"])
@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_a_date_gets_the_new_name_of_its_series_though_google_was_away_for_a_moment(
    tmp_path: Path, rewrites: str, asked: str, again: bool
) -> None:
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.change_date("google", {"location": "Hall"})
    h.rest()
    h.house.now += 600
    h.change("google", {"title": "#1 Theirs"})
    way = h.house.ways["google"]
    way.plan = lambda request: "503" if request.method == "PATCH" else ""
    h.house.safely(h.house.step, "google")
    way.plan = lambda request: ""
    h.house.now += 60
    if asked == "read again":
        h.change("google", {"notes": "Theirs"})
    if again:
        h.change("google", {"title": "#1 Once more"})
    e = h.rest()
    for x in (e, h.event("google")):
        own = x.dates[DAY] or {}
        assert (own["title"], own["location"]) == ("#1 Once more" if again else "#1 Theirs", "Hall")


@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_a_series_that_was_renamed_in_google_is_deleted_there_before_its_date_has_the_name(
    tmp_path: Path, rewrites: str
) -> None:
    """What we are about to write there is no edit that the delete could lose to."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.change_date("google", {"location": "Hall"})
    h.house.now += 60
    h.change("google", {"title": "#1 Theirs"})
    way = h.house.ways["google"]
    way.plan = lambda request: "503" if request.method == "PATCH" else ""
    h.house.safely(h.house.step, "google")
    assert fs.read_hub(h.house.store, "wall.1").title == "#1 Theirs"
    way.plan = lambda request: ""
    h.house.now += 60
    p, e = h.house.people["google"], h.event("google")
    p.told([e.id], lambda: p.remove(e))
    h.house.settle()
    h.house.check()
    assert not h.house.store.all("events")


@pytest.mark.parametrize("then", ["", "renamed again", "renamed again before we look"])
@pytest.mark.parametrize("stop", ["killed", "no answer", "not read"])
@pytest.mark.parametrize("what", ["title", "start"])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "apple" and x[1] != "reported"])
def test_a_date_is_saved_just_before_our_change_of_its_series_and_then_we_are_stopped(
    tmp_path: Path, who: str, rewrites: str, what: str, stop: str, then: str
) -> None:
    """The date gets a copy of what the series said until then. Whoever reads it later, and whoever has changed the
    series since, nobody gave it that."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    new = {"title": "#1 Ours"} if what == "title" else {"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"}
    h.say("events", "wall.1", set=new)
    way, state = h.house.ways[who], [0]
    give = way.give

    def cut(request: Any) -> Any:
        first = request.method == "PATCH" and not state[0] and (b"#1 Ours" in request.content or what == "start")
        if first:
            state[0] = 1
            h.change_date(who, {"location": "Hall"})
            h.house.now += 1
        elif state[0] == 1 and stop == "not read":
            state[0] = 2
            raise httpx.ReadTimeout("no answer")
        answer = give(request)
        if first and stop != "not read":
            state[0] = 2
            if then.endswith("look"):
                h.house.now += 1
                h.change(who, {"title": "#1 Theirs"})
            raise fs.Crash if stop == "killed" else httpx.ReadTimeout("no answer")
        return answer

    way.give = cut
    h.house.safely(h.house.step, who)
    assert state[0]
    if then == "renamed again":
        h.house.now += 30
        h.change(who, {"title": "#1 Theirs"})
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.1")
    for x in (e, *(h.event(w) for w in ("google", "outlook", "apple"))):
        date = x.dates[DAY] or {}
        assert (date["title"], date["location"]) == (x.title, "Hall")
        assert date["start"][10:] == x.start[10:]


@pytest.mark.parametrize("then", ["renamed again", "another zone", "a place"])
@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "apple" and x[1] != "reported"])
def test_a_date_is_saved_just_before_our_change_that_arrived_and_the_series_is_changed_before_we_read(
    tmp_path: Path, who: str, rewrites: str, stamps: str, then: str
) -> None:
    """We had our answer and were content. By the time we look, started anew, somebody else has changed the series."""
    if who == "outlook" and (then == "another zone" or stamps != "same"):
        pytest.skip("Outlook forgets its dates then, or knows no such thing")
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set={**WEEKLY, "tz": "Europe/London"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    does: dict[int, Callable[[], None]] = {1: lambda: h.change_date(who, {"location": "Hall"})}
    between(h, who, does)
    h.house.safely(h.house.step, who)
    assert not does
    new = {"renamed again": {"title": "#1 Theirs"}, "another zone": {"tz": "Europe/Oslo"}, "a place": {"location": "X"}}
    h.change(who, new[then])
    way = h.house.ways[who]
    way.plan = lambda request: "crash"
    with contextlib.suppress(fs.Crash):
        h.house.safely(h.house.step, who)
    h.house.ways[who].plan = None
    h.house.settle()
    e = fs.read_hub(h.house.store, "wall.1")
    assert e.title == ("#1 Theirs" if then == "renamed again" else "#1 Ours")
    for x in (e, *(h.event(w) for w in ("google", "outlook", "apple"))):
        date = x.dates[DAY] or {}
        assert (date["title"], date["location"]) == (x.title, "Hall")


@pytest.mark.parametrize("slow", [0, 5, 3600])
@pytest.mark.parametrize("dates", [False, True])
@pytest.mark.parametrize("field", ["title", "location", "start"])
def test_somebody_changes_in_google_what_we_had_just_written_there_and_had_no_answer_for(
    tmp_path: Path, field: str, dates: bool, slow: int
) -> None:
    """Theirs is the last word, also when the clock here is ahead of Google's: they had ours before them."""
    h = Home(tmp_path, "moved")
    h.house.google.skew = -slow
    h.say("events", "wall.1", set=WEEKLY)
    if dates:
        h.date(set={"notes": "its"})
    h.rest()
    h.house.now += 7200
    ours = {"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"} if field == "start" else {field: "#1 Ours"}
    theirs = {"start": "2027-11-01T19:15", "end": "2027-11-01T19:45"} if field == "start" else {field: "#1 Theirs"}
    h.say("events", "wall.1", set=ours)
    way, did = h.house.ways["google"], []
    give = way.give

    def cut(request: Any) -> Any:
        answer = give(request)
        if request.method == "PATCH" and not did:
            did.append(1)
            h.house.now += 1
            h.change("google", theirs)
            raise fs.Crash
        return answer

    way.give = cut
    h.house.safely(h.house.step, "google")
    assert did
    h.house.settle()
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event("google")):
        assert getattr(x, field) == theirs[field]


@pytest.mark.parametrize("slow", [0, 3600])
@pytest.mark.parametrize("series", ["", "a name", "another hour"])
@pytest.mark.parametrize("ours", ["cancelled", "named"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_somebody_changes_in_google_a_date_that_we_had_just_written_and_had_no_answer_for(
    tmp_path: Path, rewrites: str, ours: str, series: str, slow: int
) -> None:
    """The same for a date: who finds it cancelled and puts it back has seen our cancel."""
    h = Home(tmp_path, rewrites)
    h.house.google.skew = -slow
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 7200
    if series:
        own = {"title": "#1 New"} if series == "a name" else {"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"}
        h.say("events", "wall.1", set=own)
    h.date(set={"cancelled": True} if ours == "cancelled" else {"title": "#1 Ours"})
    way, did, p = h.house.ways["google"], [], h.house.people["google"]
    give = way.give

    def cut(request: Any) -> Any:
        answer = give(request)
        e = h.event("google")
        if request.method == "PATCH" and not did and DAY in e.dates:
            did.append(1)
            h.house.now += 10
            if ours == "cancelled":
                p.told([e.id], lambda: p.uncancel(e, DAY))
            else:
                h.change_date("google", {"title": "#1 Theirs"})
            raise fs.Crash
        return answer

    way.give = cut
    h.house.safely(h.house.step, "google")
    assert did
    h.house.settle()
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event("google")):
        date = x.dates.get(DAY, {})
        assert date is not None
        assert ours == "cancelled" or date["title"] == "#1 Theirs"


def test_a_date_is_cancelled_here_again_after_somebody_put_it_back_in_google(tmp_path: Path) -> None:
    """Our mark of the first cancel is still on it. The second did not arrive, and nobody has put it back after that."""
    h = Home(tmp_path, "moved")
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.date(set={"cancelled": True})
    h.rest()
    p, e = h.house.people["google"], h.event("google")
    p.told([e.id], lambda: p.uncancel(e, DAY))
    h.rest()
    h.house.now += 600
    h.date(set={"cancelled": True})
    way, did = h.house.ways["google"], []
    give = way.give

    def lost(request: Any) -> Any:
        if request.method == "PATCH" and not did:
            did.append(1)
            raise fs.Crash
        return give(request)

    way.give = lost
    h.house.safely(h.house.step, "google")
    assert did
    h.rest()
    assert h.event("google").dates[DAY] is None


@pytest.mark.parametrize("by", ["the same person", "us"])
@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("field", ["title", "start"])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "apple"])
def test_a_series_is_changed_and_one_date_put_back_to_what_it_was_before_we_read(
    tmp_path: Path, who: str, rewrites: str, field: str, own: bool, by: str
) -> None:
    """All is moved by an hour, but for one date. A minute later it has nothing else that is new: it was given that."""
    if (who, field) == ("outlook", "title"):
        pytest.skip("Outlook has one time for a series and its dates: it can be a copy")
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    if own:
        h.date(set={"notes": "its"})
    h.rest()
    h.house.now += 600
    ours = {"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"} if field == "start" else {"title": "#1 New"}
    old = {"start": f"{DAY}T17:15", "end": f"{DAY}T17:45"} if field == "start" else {"title": "#1 Party"}

    if by == "us":
        h.say("events", "wall.1", set=ours)
        h.house.safely(h.house.step, who)
    else:
        h.change(
            who,
            ours | ({"tz": "Europe/Oslo", "rule": h.event(who).rule} if who == "google" and field == "start" else {}),
        )
    h.house.now += 60
    h.change_date(who, old)
    h.house.settle()
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event(who)):
        date = x.dates.get(DAY) or {}
        assert {n: date.get(n) for n in old} == old


@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
@pytest.mark.parametrize("field", ["title", "start"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_date_gets_what_its_series_had_long_before(
    tmp_path: Path, who: str, rewrites: str, field: str, stamps: str
) -> None:
    """We have read the series since as we made it, so nobody can have meant the old one."""
    h = Home(tmp_path, rewrites, stamps=stamps)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    old = {n: WEEKLY[n] for n in (("title",) if field == "title" else ("start", "end"))}
    h.say("events", "wall.1", set={"title": "#1 Ours"} if field == "title" else {"end": "2027-11-01T19:45"})
    for _ in range(2):
        h.house.now += 3600
        h.rest()
    if field == "start":
        old = {n: DAY + v[10:] for n, v in old.items()}
    h.change_date(who, old)
    h.house.settle()
    h.house.check()
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event(who)):
        assert {n: (x.dates[DAY] or {})[n] for n in old} == old


@pytest.mark.parametrize("nth", [1, 2, 3, 4])
@pytest.mark.parametrize("hours", ["known", "ours", "theirs"])
@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_a_series_gets_another_zone_in_google_while_we_write(
    tmp_path: Path, rewrites: str, hours: str, nth: int
) -> None:
    """What we still have to write of its dates was said on the clocks of the zone before: the same moments. (Outlook
    drops its dates itself when somebody moves a series, and in Apple's file the person says the hours anew.)"""
    who = "google"
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    at = {"start": f"{DAY}T20:00", "end": f"{DAY}T21:30"}
    h.date(set={"notes": "its"} | (at if hours == "known" else {}))
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    new = {"start": WEEKLY["start"], "end": WEEKLY["end"], "tz": "America/New_York"}
    does: dict[int, Callable[[], None]] = {nth: lambda: h.change(who, new)}
    if hours == "ours":
        h.date(set=at)
    if hours == "theirs":
        h.change_date(who, at)
    between(h, who, does)
    h.house.settle()
    if does:
        pytest.skip("we were done by then")
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event(who)):
        assert x.tz == "America/New_York"
        assert x.dates[DAY]["start"] == f"{DAY}T14:00"


@pytest.mark.parametrize("part", ["the series", "a date"])
@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_an_edit_of_another_part_in_google_does_not_make_an_older_one_newer(
    tmp_path: Path, rewrites: str, part: str
) -> None:
    """Somebody there, then somebody here, and then somebody there says something of another part: a date of the series,
    or the series of that date. Google tells when each of them was."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later"})
    h.rest()
    h.house.now += 600
    p, e = h.house.people["google"], h.event("google")  # not `told`, which gives a colour to the series at times
    if part == "the series":
        p.change(e, {"location": "Theirs"})
    else:
        p.change_date(e, DAY, e.dates[DAY] | {"location": "Theirs"})
    h.house.now += 60
    if part == "the series":
        h.say("events", "wall.1", set={"location": "Ours"})
    else:
        h.date(set={"location": "Ours"})
    p.change_date(e, LATER, e.dates[LATER] | {"location": "more"})
    h.house.settle()
    for x in (fs.read_hub(h.house.store, "wall.1"), *(h.event(w) for w in ("google", "outlook", "apple"))):
        assert (x.location if part == "the series" else x.dates[DAY]["location"]) == "Ours"
        assert x.dates[LATER]["location"] == "more"


@pytest.mark.parametrize("stop", range(1, 8))
@pytest.mark.parametrize("touched", [False, True], ids=["", "and a date is changed meanwhile"])
@pytest.mark.parametrize("rewrites", ["kept", "moved", "local"])
def test_what_we_put_right_in_google_does_not_make_an_older_edit_newer(
    tmp_path: Path, rewrites: str, touched: bool, stop: int
) -> None:
    """Somebody moves and renames a series there, then it gets a name here, and then we bring the dates along that
    Google left behind, and are stopped. All our writes are newer than both names, and say nothing of them."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its", "start": f"{DAY}T07:30", "end": f"{DAY}T08:30"})
    h.rest()
    h.house.now += 600
    p, e = h.house.people["google"], h.event("google")
    p.change(
        e, {"title": "#1 Theirs", "start": "2027-11-01T20:00", "end": "2027-11-01T21:00", "tz": e.tz, "rule": e.rule}
    )
    h.house.now += 60
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    way, n = h.house.ways["google"], 0
    give = way.give

    def cut(request: Any) -> Any:
        nonlocal n
        n += request.method == "PATCH"
        if request.method == "PATCH" and n == 1 and touched:
            day = f"{LATER}"
            p.change_date(h.event("google"), day, fs.on_that(h.event("google"), day) | {"location": "more"})
            h.house.now += 1
        answer = give(request)
        if request.method == "PATCH" and n == stop:
            raise fs.Crash
        return answer

    way.give = cut
    for _ in range(3):
        h.house.safely(h.house.step, "google")
    h.house.settle()
    if n < stop:
        pytest.skip("it takes fewer writes")
    for x in (fs.read_hub(h.house.store, "wall.1"), *(h.event(w) for w in ("google", "outlook", "apple"))):
        assert x.title == "#1 Ours" and x.start == "2027-11-01T20:00"
        if DAY in x.dates:
            assert x.dates[DAY]["title"] == "#1 Its"
        assert not touched or x.dates[LATER]["location"] == "more"


@pytest.mark.parametrize("rewrites", ["reported", "kept", "moved", "local"])
def test_somebody_ends_a_series_in_google_that_begins_in_a_skipped_hour(tmp_path: Path, rewrites: str) -> None:
    """It begins on an earlier date there, which is left out (`_ahead`), and is still nobody's when they are done."""
    h = Home(tmp_path, rewrites)
    monthly = {"start": "2027-03-28T02:30", "end": "2027-03-28T02:45", "rrule": "FREQ=MONTHLY;BYDAY=-1SU;COUNT=12"}
    h.say("events", "wall.1", set=WEEKLY | monthly)
    h.rest()
    e = h.event("google")
    h.house.people["google"].split(e, "2027-09-26", None)
    h.house.settle()
    hub = fs.read_hub(h.house.store, "wall.1")
    assert (hub.start, hub.end) == (monthly["start"], monthly["end"])
    days = sorted(hub.spans())
    assert (days[0], days[-1]) == ("2027-03-28", "2027-08-29")


@pytest.mark.parametrize(
    "ours", [{"title": "#1 Own"}, {"location": "Hall"}, {"start": f"{DAY}T20:00", "end": f"{DAY}T21:00"}]
)
@pytest.mark.parametrize("theirs", [{"notes": "Theirs"}, {"notes": "Bring cake"}, {"location": "Club"}])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "apple"])
def test_somebody_changes_a_date_of_a_series_that_we_are_just_making_there(
    tmp_path: Path, who: str, rewrites: str, ours: dict[str, str], theirs: dict[str, str]
) -> None:
    """The series is there, and its date that has something of its own is to follow."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY | {"notes": "Bring cake"})
    h.date(set=ours)
    way, did = h.house.ways[who], []
    give = way.give

    def then(request: Any) -> Any:
        answer = give(request)
        if request.method == "POST" and not did and b"Party" in request.content:
            did.append(1)
            h.change_date(who, theirs)
        return answer

    way.give = then
    h.house.settle()
    assert did
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event(who)):
        date = x.dates.get(DAY) or {}
        want = ours | ({} if theirs == {"notes": "Bring cake"} else theirs)
        assert {n: (date.get(n) or "").strip() for n in want} == want


@pytest.mark.parametrize("stop", ["crash", "503"])
@pytest.mark.parametrize("notes", ["  Bring cake", "Theirs", ""])
def test_somebody_saves_a_date_of_a_series_that_we_were_stopped_while_making_in_outlook(
    tmp_path: Path, notes: str, stop: str
) -> None:
    """Its date was still to get its own name: that it has none yet says nothing of who has saved it."""
    h = Home(tmp_path, "moved")
    h.say("events", "wall.1", set=WEEKLY | {"notes": " Bring cake"})
    h.date(set={"title": "#1 Own"})
    way, did = h.house.ways["outlook"], []

    def plan(request: Any) -> str:
        made = bool(h.house.people["outlook"].o.events)
        if made and not did and request.method == "GET" and "instances" in str(request.url):
            did.append(1)
            return stop
        if did == [1] and request.method == "PATCH" and DAY in str(request.url):
            did.append(1)
            h.change_date("outlook", {"notes": notes})
            return "503"
        if len(did) == 2 and request.method == "GET":
            did.append(1)
            return stop
        return ""

    way.plan = plan
    for _ in range(6):
        with contextlib.suppress(fs.Crash):
            h.house.safely(h.house.step, "outlook")
            continue
        h.house.reopen()
    way.plan = lambda request: ""
    h.house.settle()
    assert len(did) == 3
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event("outlook")):
        date = x.dates.get(DAY) or {}
        assert (date.get("title"), (date.get("notes") or "").strip()) == ("#1 Own", notes.strip())


def after(h: Home, who: str, when: Callable[[Any], bool], does: Callable[[], None]) -> list[int]:
    """Somebody does this just after the first write of ours for which `when` holds was answered."""
    way, did = h.house.ways[who], []
    give = way.give

    def then(request: Any) -> Any:
        answer = give(request)
        if request.method == "PATCH" and not did and when(request):
            did.append(1)
            does()
        return answer

    way.give = then
    return did


@pytest.mark.parametrize("ahead", [0.0, 37.0, -37.0])
@pytest.mark.parametrize("first", ["theirs", "ours"])
def test_what_was_said_last_wins_though_the_clock_of_google_is_wrong(tmp_path: Path, ahead: float, first: str) -> None:
    """Google's times are brought over to our clock by the `Date` of its answers."""
    h = Home(tmp_path, "moved")
    h.house.google.skew = ahead
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    if first == "theirs":
        h.change("google", {"title": "#1 Theirs"})
        h.house.now += 20
        h.say("events", "wall.1", set={"title": "#1 Ours"})
    else:
        h.say("events", "wall.1", set={"title": "#1 Ours"})
        h.house.now += 20
        h.change("google", {"title": "#1 Theirs"})
    assert h.rest().title == ("#1 Ours" if first == "theirs" else "#1 Theirs")


@pytest.mark.parametrize("later", [2, 600])
@pytest.mark.parametrize("to", ["T00:00", "T01:30", "T20:00"])
@pytest.mark.parametrize("rewrites", ["kept", "moved"])
def test_somebody_cancels_a_date_just_after_we_moved_its_series(
    tmp_path: Path, rewrites: str, to: str, later: int
) -> None:
    """Google has answered, so it is a person's, also when the date is another day in UTC."""
    h = Home(tmp_path, rewrites, stamps="equal")
    h.say("events", "wall.1", set=WEEKLY | {"rrule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;UNTIL=20271130"})
    h.rest()
    h.house.now += 600

    def cancel() -> None:
        h.house.now += later
        p, e = h.house.people["google"], h.event("google")
        p.told([e.id], lambda: p.cancel(e, DAY))

    did = after(h, "google", lambda q: b"dateTime" in q.content, cancel)
    h.say("events", "wall.1", set={"start": f"2027-11-01{to}", "end": "2027-11-01T21:30"})
    h.house.settle()
    assert did and fs.read_hub(h.house.store, "wall.1").dates[DAY] is None
    assert h.event("google").dates[DAY] is None


@pytest.mark.parametrize("named", [False, True])
def test_somebody_in_outlook_takes_the_place_of_a_date_away_while_we_rename_its_series(
    tmp_path: Path, named: bool
) -> None:
    """Outlook drops what dates have of their own when a series is moved, not when it gets another name."""
    h = Home(tmp_path, "moved")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its", "location": "Hall"})
    h.rest()
    h.change_date("outlook", {"notes": "Bring cake"}, LATER)
    h.rest()
    h.house.now += 600
    theirs = {"location": ""} | ({"title": "#1 Theirs"} if named else {})
    did = after(h, "outlook", lambda q: b"subject" in q.content, lambda: h.change_date("outlook", theirs))
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    h.house.settle()
    assert did
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event("outlook")):
        date = x.dates[DAY] or {}
        assert (date["title"], date.get("location") or "") == ("#1 Theirs" if named else "#1 Its", "")


@pytest.mark.parametrize("stop", [False, True])
def test_somebody_moves_a_date_in_outlook_as_we_change_its_series_and_we_are_stopped(
    tmp_path: Path, stop: bool
) -> None:
    """The date has a copy of the old texts, and goes along in all but its hours, also after a restart."""
    h = Home(tmp_path, "moved", if_match="0")
    h.say("events", "wall.1", set=WEEKLY | {"location": "Hall", "notes": "Bring cake"})
    h.rest()
    h.house.now += 600
    hours = {"start": f"{DAY}T21:00", "end": f"{DAY}T22:00"}
    between(h, "outlook", {1: lambda: h.change_date("outlook", hours)})
    h.say("events", "wall.1", set={"location": "", "notes": "Bring salad"})
    if stop:
        did: list[int] = []
        way = h.house.ways["outlook"]

        def plan(request: Any) -> str:
            if request.method == "PATCH":
                did.append(1)
            elif did == [1]:
                did.append(2)
                return "crash"
            return ""

        way.plan = plan
        with contextlib.suppress(fs.Crash):
            h.house.safely(h.house.step, "outlook")
        way.plan = lambda request: ""
        h.house.reopen()
        assert 2 in did
    h.house.settle()
    for x in (fs.read_hub(h.house.store, "wall.1"), h.event("outlook")):
        date = x.dates[DAY] or {}
        assert {n: date.get(n) for n in hours} == hours
        assert not date.get("location") and (date.get("notes") or "Bring salad").strip() == "Bring salad"


@pytest.mark.parametrize("both", [False, True])
@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("who", ["outlook", "apple"])
def test_a_date_with_the_old_name_of_its_series_is_cancelled_elsewhere(
    tmp_path: Path, who: str, fails: bool, both: bool
) -> None:
    """That Google leaves the old name on a date is no edit, and keeps no date that somebody cancels."""
    h = Home(tmp_path, "moved")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"notes": "its"})
    h.rest()
    h.house.now += 600
    h.change("google", {"title": "#1 Theirs"})
    h.house.step("google")
    h.house.now += 3600
    if both:
        h.change(who, {"title": "#1 Third"})
    way = h.house.ways[who]
    way.plan = lambda request: "before" if fails and request.method in ("PUT", "PATCH") else ""
    h.house.safely(h.house.step, who)
    way.plan = lambda request: ""
    h.house.now += 3600
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.cancel(e, DAY))
    e = h.rest()
    assert e.title == ("#1 Third" if both else "#1 Theirs") and e.dates[DAY] is None


@pytest.mark.parametrize("nth", [2, 3])
@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("then", ["moves", "renames"])
@pytest.mark.parametrize("rewrites", ["reported", "kept", "moved", "local"])
def test_somebody_puts_a_date_back_in_google_as_we_move_its_series_and_changes_that(
    tmp_path: Path, rewrites: str, then: str, own: bool, nth: int
) -> None:
    """Nobody may cancel it again: that it was cancelled is older than that it is there."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Its"} if own else {"cancelled": True})
    h.date(set={"cancelled": True})
    h.rest()
    h.house.now += 600

    def back() -> None:
        p, e = h.house.people["google"], h.event("google")
        p.told([e.id], lambda: p.uncancel(e, DAY))

    def change() -> None:
        e = h.event("google")
        hours = {"start": "2027-11-01T19:15", "end": "2027-11-01T19:45", "tz": "Europe/Oslo", "rule": e.rule}
        set_there(h, "google", hours if then == "moves" else {"title": "#1 Theirs"})

    between(h, "google", {1: back, nth: change})
    h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"})
    h.house.settle()
    assert DAY in fs.read_hub(h.house.store, "wall.1").spans() and DAY in h.event("google").spans()


@pytest.mark.parametrize("rewrites", [x for _, x in GOOGLE])
def test_a_date_that_we_once_took_out_at_another_hour_is_cancelled_in_google(tmp_path: Path, rewrites: str) -> None:
    """The series says which dates we cancelled as it had left them out. This one is back since, by another id. What we
    did to it then tells nothing of a cancel by somebody now."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.say("overrides", f"wall.1@{LATER}", set={"title": "#1 Later"})
    h.rest()
    h.house.now += 600
    events = h.house.google.calendars["primary"].events
    (series,) = [e for e in events.values() if e.get("recurrence")]
    series["extendedProperties"]["private"][OUTSIDE] = f"x{LATER.replace('-', '')}T190000Z"
    h.say("overrides", f"wall.1@{LATER}", set={"location": "Hall"})
    h.rest()
    h.house.now += 600
    p, e = h.house.people["google"], h.event("google")
    p.told([e.id], lambda: p.cancel(e, LATER))
    assert h.rest().dates[LATER] is None
