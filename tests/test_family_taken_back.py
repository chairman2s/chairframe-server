"""What a person said in a calendar after something that we cannot see there any more, all before one reading
(docs/family.md, Whose change is it): they took back a change of ours whose answer was lost, or they gave a date just
what its series had said until then."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_family_between import DAY, WEEKLY, Home, fs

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
    h.change(who, back)
    after = h.rest()
    assert after.start == WEEKLY["start"] if what == "time" else getattr(after, what) == back[what]


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("how", ["after", "crash after"])
@pytest.mark.parametrize("who", SERVICES)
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
    h.change_date(who, {"title": "#1 Dinner"})
    dates = h.rest().dates
    assert dates[DAY]["title"] == "#1 Dinner" and dates[DAY]["notes"] == "Its" if own else DAY not in dates


@pytest.mark.parametrize("how", ["after", "crash after"])
@pytest.mark.parametrize("who", ["google", "apple"])
def test_a_date_that_we_cancelled_without_an_answer_is_put_back_there(tmp_path: Path, who: str, how: str) -> None:
    h = home(tmp_path)
    h.date(set={"cancelled": True})
    unheard(h, who, how)
    p, e = h.house.people[who], h.event(who)
    p.told([e.id], lambda: p.uncancel(e, DAY))
    assert DAY not in h.rest().dates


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


def test_the_same_file_saved_again() -> None:
    def text(**more: str) -> str:
        props = {"UID": "a", "DTSTART": "20271101T180000Z", "SUMMARY": "Dinner", "LAST-MODIFIED": "20271001T100000Z"}
        lines = "\r\n".join(f"{k.replace('_', '-')}:{v}" for k, v in (props | more).items())
        return f"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n{lines}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"

    later = {"LAST-MODIFIED": "20271001T110000Z"}
    assert ical.saved_again(text(**later), text())
    assert not ical.saved_again(text(), text())
    assert not ical.saved_again(text(**later, COLOR="red"), text())
    assert not ical.saved_again(text(**later, SUMMARY="Supper"), text())
