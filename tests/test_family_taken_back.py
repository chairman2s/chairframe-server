"""What a person said in a calendar after something that we cannot see there any more, all before one reading
(docs/family.md, Whose change is it): they took back a change of ours whose answer was lost, or they gave a date just
what its series had said until then."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_family_between import DAY, WEEKLY, Home, between, fs

from chairframe.family import ical

SERVICES = ("google", "outlook", "apple")
HALL, EVENING = {"location": "Hall"}, {"start": f"{DAY}T20:00", "end": f"{DAY}T21:00"}
TEXTS = {"title": ("#1 Supper", "#1 Dinner"), "location": ("Town", ""), "notes": ("Bring cake", "")}


def home(tmp_path: Path, **more: Any) -> Home:
    h = Home(tmp_path, "", **more)
    h.say("events", "wall.1", set={**WEEKLY, "title": "#1 Dinner"})
    h.rest()
    h.house.now += 600
    return h


def unheard(h: Home, who: str, how: str) -> None:
    """Our next write arrives there, and nobody hears of it."""
    way, hit = h.house.ways[who], []

    def plan(request: Any) -> str:
        if hit or "oauth" in str(request.url) or request.method not in ("PUT", "PATCH", "DELETE", "POST"):
            return ""
        hit.append(1)
        return how

    way.plan = plan
    try:
        h.house.step(who)
    except fs.Crash:
        h.house.reopen()
    assert hit
    h.house.now += 600


def our_mark(h: Home) -> str:
    (data,) = [data for _, data in h.house.apple.events().values() if "SUMMARY:#1" in data]
    return next((x for x in data.split("\r\n") if x.startswith(ical.WROTE)), "")


def keeps(h: Home, mark: str) -> None:
    """The app in which somebody has just changed the event leaves our mark in the file."""
    ((i, (_, data)),) = [x for x in h.house.apple.events().items() if "SUMMARY:#1" in x[1][1]]
    h.house.apple.put(data.replace("SUMMARY:#1", f"{mark}\r\nSUMMARY:#1", 1), i)


@pytest.mark.parametrize("how", ["after", "crash after"])
@pytest.mark.parametrize("what", ["title", "location", "notes", "time"])
@pytest.mark.parametrize("who", SERVICES)
def test_a_change_of_ours_without_an_answer_is_taken_back_there(tmp_path: Path, who: str, what: str, how: str) -> None:
    h = home(tmp_path)
    e = h.event(who)
    if what == "time":
        put = {"start": WEEKLY["start"][:11] + "19:00", "end": WEEKLY["end"][:11] + "20:00"}
        back = {"start": e.start, "end": e.end, "tz": e.tz, "rule": e.rule}
    else:
        new, old = TEXTS[what]
        put, back = {what: new}, {what: old}
    h.say("events", "wall.1", set=put)
    unheard(h, who, how)
    mark = our_mark(h)
    h.change(who, back)
    if who == "apple":
        keeps(h, mark)
    after = h.rest()
    assert after.start == WEEKLY["start"] if what == "time" else getattr(after, what) == back[what]


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("how", ["after", "crash after"])
@pytest.mark.parametrize("who", ["google", "apple"])
def test_a_change_of_a_date_without_an_answer_is_taken_back_there(
    tmp_path: Path, who: str, how: str, own: bool
) -> None:
    h = home(tmp_path)
    if own:
        h.date(set={"notes": "Its"})
        h.rest()
        h.house.now += 600
    h.date(set={"title": "#1 Its"})
    unheard(h, who, how)
    mark = our_mark(h)
    h.change_date(who, {"title": "#1 Dinner"})
    if who == "apple":
        keeps(h, mark)
    dates = h.rest().dates
    assert dates[DAY]["title"] == "#1 Dinner" and dates[DAY]["notes"] == "Its" if own else DAY not in dates


@pytest.mark.parametrize("how", ["after", "crash after"])
@pytest.mark.parametrize("who", ["google", "apple"])
def test_a_date_that_we_cancelled_without_an_answer_is_put_back_there(tmp_path: Path, who: str, how: str) -> None:
    h = home(tmp_path)
    h.date(set={"cancelled": True})
    unheard(h, who, how)
    p, e, mark = h.house.people[who], h.event(who), our_mark(h)
    p.told([e.id], lambda: p.uncancel(e, DAY))
    if who == "apple":
        keeps(h, mark)
    assert DAY not in h.rest().dates


@pytest.mark.parametrize("how", ["before", "crash"])
@pytest.mark.parametrize("what", ["a name", "hours", "a date's name", "a date's hours", "a date cancelled"])
@pytest.mark.parametrize("who", SERVICES)
def test_saved_there_with_no_change_after_a_change_of_ours_that_never_arrived(
    tmp_path: Path, who: str, what: str, how: str
) -> None:
    """That takes nothing back."""
    h = home(tmp_path)
    day = DAY if "date" in what else None
    at = day or WEEKLY["start"][:10]
    put: dict[str, Any] = {"title": "#1 Supper"}
    if "hours" in what:
        put = {"start": f"{at}T20:00", "end": f"{at}T21:00"}
    elif "cancelled" in what:
        put = {"cancelled": True}
    if day:
        h.date(set=put)
    else:
        h.say("events", "wall.1", set=put)
    unheard(h, who, how)
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.again(e, day, "", "it is"))
    h.rest()
    for e in (h.event(who), fs.read_hub(h.house.store, "wall.1")):
        own = e.dates.get(DAY) if day else {"title": e.title, "start": e.start, "end": e.end}
        assert own is None and DAY in e.dates if "cancelled" in what else put.items() <= own.items()


@pytest.mark.parametrize("who", SERVICES)
def test_a_change_of_ours_that_never_arrived_is_written_again(tmp_path: Path, who: str) -> None:
    """Somebody changed something else there since: that it has its old name says nothing."""
    h = home(tmp_path)
    h.say("events", "wall.1", set={"title": "#1 Supper"})
    unheard(h, who, "before")
    h.change(who, {"location": "Hall"})
    e = h.rest()
    assert (e.title, e.location) == ("#1 Supper", "Hall")


@pytest.mark.parametrize("also", [{}, EVENING, HALL])
@pytest.mark.parametrize("by", ["here", "there"])
@pytest.mark.parametrize("what", ["title", "location", "notes"])
@pytest.mark.parametrize("who", SERVICES)
def test_a_date_is_given_the_text_that_its_series_had_until_now(
    tmp_path: Path, who: str, what: str, by: str, also: dict[str, str]
) -> None:
    """Ten minutes after the series got another, and before we have read either."""
    if what in also:
        also = {"notes": "Own"}
    h = home(tmp_path)
    new, old = TEXTS[what]
    if by == "here":
        h.say("events", "wall.1", set={what: new})
        h.house.step(who)
    else:
        h.change(who, {what: new})
    h.house.now += 600
    h.change_date(who, {what: old, **also})
    own = h.rest().dates[DAY] or {}
    assert own[what] == old and all(own[f] == v for f, v in also.items() if f not in ("start", "end"))


@pytest.mark.parametrize("also", [{}, {"notes": "Own"}])
@pytest.mark.parametrize("by", ["here", "there"])
@pytest.mark.parametrize("who", SERVICES)
def test_a_date_is_given_the_hours_that_its_series_had_until_now(
    tmp_path: Path, who: str, by: str, also: dict[str, str]
) -> None:
    h = home(tmp_path)
    put = {"start": WEEKLY["start"][:11] + "20:00", "end": WEEKLY["end"][:11] + "21:00"}
    if by == "here":
        h.say("events", "wall.1", set=put)
        h.house.step(who)
    else:
        e = h.event(who)
        h.change(who, {**put, "tz": e.tz, "rule": e.rule})
    h.house.now += 600
    h.change_date(who, {"start": f"{DAY}{WEEKLY['start'][10:]}", "end": f"{DAY}{WEEKLY['end'][10:]}", **also})
    h.rest()
    assert h.house.store.get("overrides", f"wall.1@{DAY}")["start"] == f"{DAY}{WEEKLY['start'][10:]}"


@pytest.mark.parametrize("follows", ["0", "1"])
def test_the_old_name_of_a_date_in_outlook_that_was_saved_before_its_series(tmp_path: Path, follows: str) -> None:
    """Outlook leaves the copy there. Nobody gave it that."""
    h = home(tmp_path, master_follows=follows)
    h.change_date("outlook", HALL)
    h.house.now += 600
    h.change("outlook", {"title": "#1 Supper"})
    own = h.rest().dates[DAY]
    assert own and own["location"] == "Hall" and own["title"] == "#1 Supper"


@pytest.mark.parametrize("how", ["before", "crash"])
@pytest.mark.parametrize("who", SERVICES)
def test_saved_there_with_another_name_of_its_zone_before_a_change_of_ours_that_never_arrived(
    tmp_path: Path, who: str, how: str
) -> None:
    """We send the zone as it is written there. That it is there does not show that the name we sent was."""
    h = Home(tmp_path, "")
    h.say("events", "wall.1", set={**WEEKLY, "title": "#1 Dinner", "rrule": "", "tz": "America/New_York"})
    h.rest()
    h.house.now += 600
    h.say("events", "wall.1", set={"title": "#1 Supper"})
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.again(e, None, "", "Eastern Standard Time" if who == "outlook" else "US/Eastern"))
    unheard(h, who, how)
    h.rest()
    assert [h.event(x).title for x in SERVICES] == ["#1 Supper"] * 3


@pytest.mark.parametrize("what", ["deleted", "a date cancelled", "a name"])
@pytest.mark.parametrize("who", SERVICES)
def test_saved_there_with_no_change_while_we_may_only_read(tmp_path: Path, who: str, what: str) -> None:
    """Between our reading and our write, which is refused. That is an answer: it was not done, so nothing is in doubt,
    and once we may write again it is."""
    h = home(tmp_path)
    if what == "deleted":
        h.say("events", "wall.1", delete=True)
    elif what == "a name":
        h.say("events", "wall.1", set={"title": "#1 Supper"})
    else:
        h.date(set={"cancelled": True})
    h.house.now += 600
    way, p, e = h.house.ways[who], h.house.people[who], h.event(who)
    between(h, who, {1: lambda: p.told([e.id], lambda: p.again(e, None, "", "it is"))})
    way.read_only = True
    h.house.step(who)
    h.house.now += 600
    way.read_only = False
    h.house.settle()
    h.house.check()
    there = [x for x in p.all().values() if x.mark == "#1"]
    if what == "deleted":
        assert not there and not h.house.store.all("events")
    elif what == "a name":
        assert [x.title for x in there] == ["#1 Supper"]
    else:
        assert there[0].dates[DAY] is None
