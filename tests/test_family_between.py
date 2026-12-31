"""What people do in a service between two of our requests, or while a date is asleep because its series is too short to
have it: what any of them said is not lost, and what nobody said does not appear. As tests/test_family_amid.py."""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "tools")]
import family_stress as fs  # noqa: E402
from test_family_amid import DAY, SERVICES, WEEKLY, Home  # noqa: E402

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
    """Outlook shows the old text on a date of its own from then on, and it is not we who left it there."""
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
    old = {"title": "#1 Party", "location": "Old", "notes": "x" * 3000}[field]
    assert (e.dates[DAY] or {})[field] == old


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
