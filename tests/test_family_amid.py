"""Somebody edits an event in a service in the instant before one of our writes to it arrives there, and what two
sides say at the same time of a series and of one of its dates. With the household of tools/family_stress.py: nothing
may be lost, invented or different anywhere (docs/family.md, Sync)."""

from __future__ import annotations

import contextlib
import random
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "tools")]

import family_stress as fs  # noqa: E402

DAY = "2027-11-08"
AT = {"start": "2027-11-01T17:15", "end": "2027-11-01T17:45", "tz": "Europe/Oslo", "all_day": False}
WEEKLY = {"title": "#1 Party", "rrule": "FREQ=WEEKLY;UNTIL=20271122T225959Z", **AT}
OWN = {"title": "#1 Old", "start": f"{DAY}T07:30", "end": f"{DAY}T08:30"}
SERVICES = [*(("google", x) for x in ("reported", "kept", "moved", "local")), ("outlook", ""), ("apple", "")]


class Home:
    def __init__(self, folder: Path, rewrites: str, **more: str) -> None:
        fixed = {"filters_uid": "1", "if_match": "1", "rewrites": rewrites or "reported", "stamps": "later", **more}
        self.house = fs.House(folder, 1, fs.Options(fixed))
        self.house.trouble, self.house.quiet, self.n = 0.0, True, 0

    def say(self, coll: str, key: str, **op: Any) -> None:
        self.n += 1
        got = self.house.said_here("wall", {"id": str(self.n), "coll": coll, "key": key, **op})
        assert "error" not in got, got
        self.house.now += 60

    def date(self, **op: Any) -> None:
        self.say("overrides", f"wall.1@{DAY}", **op)

    def event(self, who: str) -> Any:
        (e,) = self.house.people[who].all().values()
        return e

    def change(self, who: str, fields: dict[str, Any]) -> None:
        p, e = self.house.people[who], self.event(who)
        whole = {"start": e.start, "end": e.end, "tz": e.tz, "rule": e.rule} if who == "apple" else {}
        if who == "outlook":  # who moves a series there says its pattern again: for these tests always each Monday
            pattern = {"type": "weekly", "interval": 1, "daysOfWeek": ["monday"], "firstDayOfWeek": "monday"}
            until = {"type": "endDate", "startDate": fields.get("start", "")[:10], "endDate": "2027-11-22"}
            p.m.graph, p.r = lambda start: {"pattern": pattern, "range": until}, random.Random(1)
        p.told([e.id], lambda: p.change(e, whole | fields))

    def change_date(self, who: str, fields: dict[str, Any], day: str = DAY) -> None:
        p, e = self.house.people[who], self.event(who)
        p.told([e.id], lambda: p.change_date(e, day, (e.dates.get(day) or fs.on_that(e, day)) | fields))

    def cancel_date(self, who: str) -> None:
        p, e = self.house.people[who], self.event(who)
        p.told([e.id], lambda: p.cancel(e, DAY))

    def rest(self) -> Any:
        self.house.settle()
        self.house.check()
        (key,) = self.house.store.all("events")
        return fs.read_hub(self.house.store, key)


OURS: dict[str, Any] = {
    "a name for the date": lambda h: h.date(set={"title": "#1 Ours"}),
    "a time for the date": lambda h: h.date(set={"start": f"{DAY}T07:30", "end": f"{DAY}T08:30"}),
    "a name for the series": lambda h: h.say("events", "wall.1", set={"title": "#1 Ours"}),
    "names for the series and the date": lambda h: (
        h.say("events", "wall.1", set={"title": "#1 Ours"}),
        h.date(set={"title": "#1 Its"}),
    ),
    "its date as the others": lambda h: h.date(delete=True),
    "a name for the series of such a date": lambda h: h.say("events", "wall.1", set={"title": "#1 Ours"}),
    "another time": lambda h: h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"}),
    "another time for the series of such a date": lambda h: h.say(
        "events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T18:45"}
    ),
}
THEIRS: dict[str, Any] = {
    "the series is moved": lambda h, who: h.change(
        who,
        {
            **{k: getattr(h.event(who), k) for k in ("tz", "rule")},
            "start": "2027-11-01T20:00",
            "end": "2027-11-01T21:00",
        },
    ),
    "the series is renamed": lambda h, who: h.change(who, {"location": "Club", "title": "#1 Theirs"}),
    "the date has notes": lambda h, who: h.change_date(who, {"notes": "theirs"}),
    "the date has a time": lambda h, who: h.change_date(who, {"start": f"{DAY}T21:00", "end": f"{DAY}T21:30"}),
    "the date is cancelled": lambda h, who: h.cancel_date(who),
}


@pytest.mark.parametrize("nth", [1, 2, 3])
@pytest.mark.parametrize("theirs", THEIRS)
@pytest.mark.parametrize("ours", OURS)
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_an_edit_there_in_the_instant_before_our_write(
    tmp_path: Path, who: str, rewrites: str, ours: str, theirs: str, nth: int
) -> None:
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    if "such" in ours or ours == "its date as the others":
        h.date(set=OWN)
    h.rest()
    h.house.now += 600
    OURS[ours](h)
    way, writes = h.house.ways[who], 0
    give = way.give

    def amid(request: Any) -> Any:
        nonlocal writes
        if request.method in ("PUT", "PATCH", "DELETE"):
            writes += 1
            if writes == nth:
                h.house.now += 1
                THEIRS[theirs](h, who)
        return give(request)

    way.give = amid
    if ours.startswith("another time") and theirs.startswith("the date") and rewrites == "reported" and nth == 1:
        # Google undoes it with our move, and nothing there tells any more what it was (docs/family-google.md, 4)
        with contextlib.suppress(fs.Broken):
            h.rest()
        return
    if ours.startswith("another time") and theirs.endswith("cancelled") and rewrites == "kept" and nth == 1:
        # Nothing tells it from what Google itself does to an exception of a series that is moved (the same, 1)
        with contextlib.suppress(fs.Broken):
            h.rest()
        here = fs.read_hub(h.house.store, "wall.1")
        for e in (here, *(h.event(x) for x in ("google", "outlook", "apple"))):
            assert e.dates.get(DAY, {}) is not None and e.start == "2027-11-01T18:15", "the date stays, everywhere"
            assert (e.dates.get(DAY) or {}).get("title", "") == (here.dates.get(DAY) or {}).get("title", "")
        return
    h.rest()
    if writes < nth:
        pytest.skip("it takes fewer writes")


@pytest.mark.parametrize("own", ["here", "there", None])
@pytest.mark.parametrize("moved", [True, False])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_another_zone_there_and_another_time_here(
    tmp_path: Path, who: str, rewrites: str, moved: bool, own: str | None
) -> None:
    """07:30 in Oslo is 06:30 in London. A date with a time of its own keeps its moment when the zone that somebody
    gave the series there does not stay, and a time that somebody gives the date itself is meant in the zone it is
    said in."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set=OWN)
    h.rest()
    e = h.event(who)
    h.change(who, {"start": e.start, "end": e.end, "tz": "Europe/London"})
    h.house.now += 60
    if own == "there":
        h.change_date(who, {"start": f"{DAY}T10:00", "end": f"{DAY}T11:00"})
        h.house.now += 60
    if own == "here":
        h.date(set={"start": f"{DAY}T10:00", "end": f"{DAY}T11:00"})
    if moved:
        h.say("events", "wall.1", set={"start": "2027-11-01T18:15", "end": "2027-11-01T20:15"})
    e = h.rest()
    assert e.tz == ("Europe/Oslo" if moved else "Europe/London")
    at = (e.dates.get(DAY) or {}).get("start")
    if own == "there":
        assert at == (f"{DAY}T11:00" if moved else f"{DAY}T10:00")
    elif own == "here":
        assert at == (f"{DAY}T10:00" if moved else f"{DAY}T09:00")


@pytest.mark.parametrize("date", [True, False])
@pytest.mark.parametrize("refused", ["412", "503"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_person_takes_back_an_edit_that_kept_our_write_out(
    tmp_path: Path, who: str, rewrites: str, refused: str, date: bool
) -> None:
    """Our change was refused, so what we meant to write never was there. That somebody later says what it would have
    said is their own doing, and not our change that arrived after all."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Ours"})
    if date:
        h.date(set={"title": "#1 Its"})
    way, places = h.house.ways[who], ["Club", ""]
    give = way.give

    def say(place: str) -> None:
        h.house.now += 1
        h.change_date(who, {"location": place}) if date else h.change(who, {"location": place})

    def amid(request: Any) -> Any:
        if request.method in ("PUT", "PATCH") and places:
            say(places.pop(0))
            if refused == "503":
                return httpx.Response(503, request=request)
        return give(request)

    way.give = amid
    e = h.rest()
    assert e.title == "#1 Ours" and e.location == ""
    its = {f: v for f, v in e.dates.get(DAY, {}).items() if f in ("title", "location") and v}
    assert its == ({"title": "#1 Its"} if date else {})


@pytest.mark.parametrize("told", [True, False])
@pytest.mark.parametrize("back", ["google", "outlook", "apple", "wall"])
@pytest.mark.parametrize("who", ["google", "outlook", "apple"])
def test_a_date_that_was_asleep_when_somebody_puts_the_series_back(
    tmp_path: Path, who: str, back: str, told: bool
) -> None:
    """Somebody names a date, and at the same time the series is moved past it here. Then somebody who has seen
    neither gives the series times with which it has that date again: that is no word about the name."""
    if who == back:
        pytest.skip("they have seen it")
    h = Home(tmp_path, "reported")
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.change_date(who, {"title": "#1 Theirs"})
    h.house.now += 60
    late = {"start": "2027-12-03T03:30", "end": "2027-12-03T04:30", "rrule": "FREQ=WEEKLY;UNTIL=20271223T225959Z"}
    h.say("events", "wall.1", set=late)
    h.house.quiet = True
    h.house.step(who)
    h.house.now += 60
    if told and back != "wall":  # but not of the name: nothing there shows it
        h.house.step(back)
        h.house.now += 60
    if back == "wall":
        h.say("events", "wall.1", set={**AT, "rrule": WEEKLY["rrule"]})
    else:
        rule = "FREQ=WEEKLY;BYDAY=MO;UNTIL=20271122T225959Z"
        when = {"start": "2027-11-01T16:15", "end": AT["end"], "tz": AT["tz"], "rule": rule}
        h.change(back, when)
        h.house.now += 60
        h.house.step(back)
    assert h.rest().dates[DAY]["title"] == "#1 Theirs"


@pytest.mark.parametrize("longer", ["wall", "google", "outlook", "apple"])
@pytest.mark.parametrize("timed", [True, False])
@pytest.mark.parametrize("shorter", ["wall", "google", "apple"])
@pytest.mark.parametrize("rewrites", ["reported", "kept", "moved", "local"])
def test_a_series_is_made_shorter_and_later_longer(
    tmp_path: Path, rewrites: str, shorter: str, timed: bool, longer: str
) -> None:
    """A date with a name of its own is not in the series for a while. Nobody has cancelled it."""
    h = Home(tmp_path, rewrites)
    day = {"start": "2027-09-27", "end": "2027-09-28"}
    h.say("events", "wall.1", set={"title": "#1 Party", "rrule": "FREQ=WEEKLY;BYDAY=MO,FR", "all_day": True, **day})
    h.say("overrides", "wall.1@2027-12-10", set={"title": "#1 Other"})
    h.say("overrides", "wall.1@2027-10-11", set={"title": "#1 More"})
    h.rest()
    rule = "FREQ=WEEKLY;BYDAY=MO,FR;UNTIL=20271014"
    if shorter == "wall":
        h.say("events", "wall.1", set={"rrule": rule})
    else:
        h.change(shorter, {**day, "tz": h.event(shorter).tz, "rule": rule})
        h.house.now += 60
    h.rest()
    new = {"start": "2027-10-30T16:30", "end": "2027-10-30T17:30", "tz": "Europe/Oslo"}
    new = new if timed else {"start": "2027-10-30", "end": "2027-10-31"}
    rule = "FREQ=DAILY;UNTIL=20280517" + "T215959Z" * timed
    if longer == "wall":
        h.say("events", "wall.1", set={**new, "all_day": not timed, "rrule": rule})
    else:
        h.change(longer, {"tz": h.event(longer).tz, **new, "rule": rule})
        h.house.now += 60
    assert None not in h.rest().dates.values()


@pytest.mark.parametrize("back", ["google", "outlook", "apple"])
@pytest.mark.parametrize("own", ["a name", "cancelled"])
def test_a_date_that_all_had_seen_wakes_up_with_what_it_had(tmp_path: Path, own: str, back: str) -> None:
    """The series goes on without a date for a while, and then has it again. Nobody took away what it had."""
    h = Home(tmp_path, "reported")
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"} if own == "a name" else {"cancelled": True})
    h.rest()
    h.say(
        "events",
        "wall.1",
        set={"start": "2027-12-03T03:30", "end": "2027-12-03T04:30", "rrule": "FREQ=WEEKLY;UNTIL=20271223T225959Z"},
    )
    h.rest()
    rule = "FREQ=WEEKLY;BYDAY=MO;UNTIL=20271122T225959Z"
    h.change(back, {"start": AT["start"], "end": AT["end"], "tz": AT["tz"], "rule": rule})
    h.house.now += 60
    day = h.rest().dates[DAY]
    assert day["title"] == "#1 Its" if own == "a name" else day is None


@pytest.mark.parametrize("rewrites", ["reported", "kept", "moved", "local"])
def test_a_date_is_put_back_with_the_text_that_its_series_had(tmp_path: Path, rewrites: str) -> None:
    """We wrote the date as its series was. Somebody cancels it, the series gets other notes, and it is put back there:
    what it shows then is what that person sees, and not a write of ours that came just after the other notes."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, "notes": "first"})
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.cancel_date("google")
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"notes": "second"})
    h.rest()
    h.house.now += 600
    p, e = h.house.people["google"], h.event("google")
    p.told([e.id], lambda: p.uncancel(e, DAY))
    seen = h.event("google").dates[DAY]
    assert h.rest().dates[DAY]["title"] == seen["title"]
    assert h.event("google").dates[DAY].get("notes") == seen.get("notes")


@pytest.mark.parametrize("date", [True, False])
@pytest.mark.parametrize("first", ["before", "503", "crash", "after"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_person_takes_back_an_edit_after_a_write_without_an_answer(
    tmp_path: Path, who: str, rewrites: str, first: str, date: bool
) -> None:
    """The first try has no answer. By the next look somebody has changed the event, so it came before that or never
    comes: what they take back after that look is their own doing."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    h.date(set={"title": "#1 Its"})
    way, places = h.house.ways[who], ["Club", ""]
    way.plan = lambda request: first if request.method in ("PUT", "PATCH") else ""
    h.house.safely(h.house.step, who)
    way.plan = None
    h.house.now += 7200
    give, other = way.give, "2027-11-15"

    def amid(request: Any) -> Any:
        if request.method in ("PUT", "PATCH") and places:
            h.house.now += 1
            place = {"location": places.pop(0)}
            h.change_date(who, place, other) if date else h.change(who, place)
        return give(request)

    way.give = amid
    e = h.rest()
    assert e.dates[DAY]["title"] == "#1 Its"
    if not places:
        assert e.location == "" and not e.dates.get(other, {}).get("location")


@pytest.mark.parametrize("what", ["a name", "a time", "notes"])
@pytest.mark.parametrize("cut", ["amid", "stopped", "late"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_date_that_we_take_from_its_series_while_somebody_changes_it(
    tmp_path: Path, who: str, rewrites: str, cut: str, what: str
) -> None:
    """The wall ends the series before the date, just when somebody there gives the date something of its own. Nobody
    sees the date then, but when the series goes on it is there with that."""
    h = Home(tmp_path, rewrites, master_follows="1")
    h.say("events", "wall.1", set=WEEKLY)
    h.rest()
    h.house.now += 600
    own = {
        "a name": {"title": "#1 Its"},
        "a time": {"start": "2027-11-15T09:00", "end": "2027-11-15T09:30"},
        "notes": {"notes": "its"},
    }[what]
    h.say("events", "wall.1", set={"rrule": "FREQ=WEEKLY;UNTIL=20271108T225959Z"})
    way, writes = h.house.ways[who], 0
    give = way.give

    def amid(request: Any) -> Any:
        nonlocal writes
        if request.method in ("PUT", "PATCH"):
            writes += 1
            if writes == 1:
                h.house.now += 1
                h.change_date(who, own, "2027-11-15")
        return give(request)

    way.give = amid
    if cut != "amid":  # the date is there still when we come back, with our write done and nothing else
        n = 0

        def plan(request: Any) -> str:
            nonlocal n
            n += request.method in ("PUT", "PATCH")
            return "crash after" if n == 1 and request.method in ("PUT", "PATCH") else ""

        way.plan = plan
        h.house.safely(h.house.step, who)
        way.plan = None
        h.house.now += 7200 if cut == "late" else 60
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"rrule": WEEKLY["rrule"]})
    got = h.rest().dates.get("2027-11-15") or {}
    assert {f: got.get(f) for f in own} == own


@pytest.mark.parametrize("own", ["a name", "cancelled", "a newer name", "taken away"])
@pytest.mark.parametrize("when", ["before", "amid", "after"])
@pytest.mark.parametrize(("who", "rewrites"), [x for x in SERVICES if x[0] != "outlook"])
def test_the_wall_ends_a_series_that_somebody_makes_longer(
    tmp_path: Path, who: str, rewrites: str, when: str, own: str
) -> None:
    """Their rule may win. Then its dates are as they were: nobody has said a thing of them."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"cancelled": True} if own == "cancelled" else {"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    e = h.event(who)
    longer = {"start": e.start, "end": e.end, "tz": e.tz, "rule": "FREQ=WEEKLY;UNTIL=20271206T225959Z"}

    def person() -> None:
        h.house.now += 60
        h.change(who, longer)

    def take_away() -> None:
        h.house.now += 60
        e, p = h.event(who), h.house.people[who]
        p.told([e.id], lambda: p.change_date(e, DAY, fs.on_that(e, DAY)))

    if when == "before":
        person()
    if own == "a newer name":
        h.date(set={"title": "#1 New"})
    h.say("events", "wall.1", set={"rrule": "FREQ=WEEKLY;UNTIL=20271101T225959Z", "location": "Club"})
    way, todo = h.house.ways[who], [person] if when == "amid" else []
    if own == "taken away" and when == "amid":
        todo.insert(0, take_away)
    give = way.give

    def amid(request: Any) -> Any:
        if request.method in ("PUT", "PATCH") and todo:
            todo.pop()()
        return give(request)

    way.give = amid
    if when == "after":
        person()
    e = h.rest()
    if not e.rule.endswith("20271206T225959Z"):  # and here it is when the wall lets the series go on
        h.say("events", "wall.1", set={"rrule": WEEKLY["rrule"]})
        e = h.rest()
    if own == "cancelled":
        assert e.dates[DAY] is None
    else:
        gone = own == "taken away" and when == "amid"
        assert not todo
        name = "#1 Party" if gone else "#1 New" if own == "a newer name" else "#1 Its"
        assert e.dates.get(DAY, {"title": e.title})["title"] == name


@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_what_a_series_leaves_behind_there_is_older_than_what_the_wall_says(
    tmp_path: Path, who: str, rewrites: str
) -> None:
    """Somebody ends the series there before a date of its own, after the wall gave that date a new name."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set=WEEKLY)
    h.date(set={"title": "#1 Its"})
    h.rest()
    h.house.now += 600
    h.date(set={"title": "#1 New"})
    e = h.event(who)
    end = "20271101" if who == "outlook" else "20271101T225959Z"
    p = h.house.people[who]
    rule = {"start": e.start, "end": e.end, "tz": e.tz, "rule": f"FREQ=WEEKLY;BYDAY=MO;UNTIL={end}"}
    p.told([e.id], lambda: p.change(e, rule))
    h.house.now += 60
    h.rest()
    h.say("events", "wall.1", set={"rrule": WEEKLY["rrule"]})
    assert h.rest().dates[DAY]["title"] == "#1 New"


@pytest.mark.parametrize("refused", ["503", "429"])
@pytest.mark.parametrize(("who", "rewrites"), SERVICES)
def test_a_person_says_what_a_refused_write_of_ours_would_have_said(
    tmp_path: Path, who: str, rewrites: str, refused: str
) -> None:
    """The wall takes the place away, which is refused, and gives another, which is refused too. Then somebody there
    takes the place away: they are the last, and it was not our first write."""
    h = Home(tmp_path, rewrites)
    h.say("events", "wall.1", set={**WEEKLY, "location": "Old"})
    h.rest()
    h.house.now += 600
    way = h.house.ways[who]
    way.plan = lambda request: refused if request.method in ("PUT", "PATCH") else ""
    for place in ("", "Club"):
        h.say("events", "wall.1", set={"location": place})
        h.house.safely(h.house.step, who)
        h.house.now += 7200
    way.plan = None
    h.change(who, {"location": ""})
    h.house.now += 60
    assert h.rest().location == ""
