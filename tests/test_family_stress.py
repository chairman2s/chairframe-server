"""A small run of tools/family_stress.py, and the shortest way to each fault it found.

The big run is `uv run python tools/family_stress.py --seeds 90001-90020 --shards 4`."""

import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from family_fakes.outlook_fake import OutlookFake

from chairframe.family.model import Series
from chairframe.family.outlook import OutlookCalendar, Tokens

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import family_stress as stress

KIND = {"filters_uid": "1", "rewrites": "reported"}  # without the faults below that need another answer from a service
TUESDAYS = {"type": "weekly", "interval": 1, "daysOfWeek": ["tuesday"]}


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_all_sides_end_the_same(seed: int) -> None:
    out = stress.family(seed, 150, stress.Options(dict(KIND), gaps=False), lambda line: None)
    assert out["wrong"] == []
    assert sum(out["edits"].values()) >= 150


def test_a_household_with_two_of_the_services() -> None:
    out = stress.family(5, 100, stress.Options(dict(KIND), gaps=False, services=("google", "apple")), lambda line: None)
    assert (out["wrong"], out["edits"].get("outlook")) == ([], None)


@pytest.fixture
def house(tmp_path: Path) -> Iterator[stress.House]:
    """A household with all three services, and nothing going wrong on the way."""
    h = stress.House(tmp_path, 1, stress.Options(dict(KIND)))
    h.trouble, h.quiet = 0.0, True
    yield h
    h.store.close()


def make(h: stress.House, **event: Any) -> None:
    op = {"id": "1", "coll": "events", "key": "wall.1", "set": {"title": "#1 Dinner", "all_day": False, **event}}
    (answer,) = h.store.apply("wall", [op], tz="Europe/Oslo")
    assert "error" not in answer, answer


def test_a_series_that_begins_at_a_skipped_time(house: stress.House) -> None:
    make(house, start="2027-03-28T02:30", end="2027-03-28T03:30", tz="Europe/Oslo", rrule="FREQ=WEEKLY")
    house.settle()
    hub = [stress.read_hub(house.store, "wall.1")]
    assert house.compare("google", hub, stress.read_google(house.google)) == []


def outlook(o: OutlookFake) -> OutlookCalendar:
    o.refresh.add("rt0")
    client = o.client()
    tokens = Tokens("client-1", {"access_token": "", "expires_at": 0, "refresh_token": "rt0"}, lambda d: None, client)
    return OutlookCalendar(tokens, tz="Europe/Oslo", client=client, now=lambda: o.time, sleep=lambda s: None)


def series(start: str, end: str, tz: str = "Europe/Oslo", rrule: str = "", **overrides: Any) -> Series:
    return Series(
        title="Dinner", start=start, end=end, all_day=len(start) == 10, tz=tz if len(start) > 10 else "",
        location="", notes="", rrule=rrule, overrides=overrides.get("overrides", {}),
    )  # fmt: skip


ONE = series("2027-05-04T17:00", "2027-05-04T18:00")


def test_a_deleted_event_when_outlook_does_not_filter_by_uid() -> None:
    o = OutlookFake()
    o.filters_uid, o.keeps_deleted_readable = False, True
    calendar = outlook(o)
    made = calendar.create("wall.1", ONE)
    token = calendar.changes(None).token
    o.person_deletes(made.remote_id)
    o.time += 25 * 3600
    assert [r.remote_id for r in calendar.changes(token).items if not r.deleted] == []
    assert calendar.get(made.remote_id) is None


def test_a_date_that_becomes_all_day_and_reaches_the_next() -> None:
    daily = series("2027-05-04T03:00", "2027-05-04T04:30", rrule="FREQ=DAILY")
    calendar = outlook(OutlookFake())
    made = calendar.create("wall.1", daily)
    long = replace(daily, overrides={"2027-05-10": {"start": "2027-05-10", "end": "2027-05-12"}})
    if calendar.fits(long) is None:
        calendar.update(made, long)  # refused: Modified occurrence is crossing or overlapping adjacent occurrence


def test_one_date_of_an_all_day_series_from_another_zone_gets_a_time() -> None:
    o = OutlookFake()
    calendar = outlook(o)
    zone = "Eastern Standard Time"
    e = o.person_makes(
        subject="School", isAllDay=True, start={"dateTime": "2027-03-09T00:00:00", "timeZone": zone},
        end={"dateTime": "2027-03-10T00:00:00", "timeZone": zone},
        recurrence={"pattern": TUESDAYS, "range": {"type": "noEnd", "startDate": "2027-03-09"}},
    )  # fmt: skip
    there = calendar.get(e.id)
    assert there and there.series
    at_seven = {"2027-03-16": {"start": "2027-03-16T07:00", "end": "2027-03-16T07:30"}}
    calendar.update(there, replace(there.series, overrides=at_seven))
    now = calendar.get(e.id)
    assert now and now.series and now.series.overrides == at_seven


def test_an_invitation_in_two_calendars_split_on_the_wall(house: stress.House) -> None:
    e = stress.Ev("", "#1 Invitation", "School", "", "2027-05-04T17:00", "2027-05-04T18:00", "Europe/Oslo")
    e.rule = "FREQ=WEEKLY;COUNT=5"
    for service in ("google", "outlook"):
        house.land(service, e, "1@example.org")
        house.settle()
    (key,) = house.store.all("events")
    split = {"id": "2", "coll": "events", "key": key, "split": "2027-05-04", "to": "wall.2"}
    (answer,) = house.store.apply("wall", [split | {"set": {"title": "#2 Ours"}}], tz="Europe/Oslo")
    assert "error" not in answer, answer
    house.settle()
    copies = [x for x in stress.read_google(house.google).values() if x.mark == "#1"]
    assert (len(copies), list(house.store.all("events"))) == (1, ["wall.2"])


def test_a_second_time_is_written_without_its_mark() -> None:
    """In UTC no time comes twice, and what the pretend phone writes has to be a calendar file."""
    e = stress.Ev("1", "#1", "", "", "2027-10-31T00:30", "2027-10-31T01:30*", "UTC")
    assert "DTEND:20271031T013000Z" in stress.write_ics(e, "1", 0.0)
    assert stress.convert("2027-10-31T02:30*", "Europe/Oslo", "Europe/Oslo") == "2027-10-31T02:30*"


def lengths(way: str, start: str, end: str, rule: str = "FREQ=WEEKLY;COUNT=3") -> tuple[list[int], list[int]]:
    """Of each date, in minutes: here, and as the service may show it."""
    e = stress.Ev("1", "#1", "", "", start, end, "Europe/Oslo", rule, way=way)
    here, there = ([b - a for a, b, *_ in e.occurrences(shown)] for shown in (False, True))
    return here, there


def test_a_skipped_start_as_each_side_may_show_it() -> None:
    """Of Google and Outlook nobody knows; of a calendar file RFC 5545 says it, in 3.3.5 and 3.8.5.3."""
    middle, first = ("2027-03-21T02:15", "2027-03-21T04:15"), ("2027-03-28T02:15", "2027-03-28T04:15")
    assert lengths("alone", *middle) == ([120, 120, 120], [120, 60, 120])
    assert lengths("alone", *first) == ([120, 120, 120], [60, 120, 120])
    assert lengths("exact", *middle) == ([120, 120, 120], [120, 120, 120])
    assert lengths("exact", *first) == ([120, 120, 120], [60, 60, 60])


def test_a_date_during_which_the_clocks_change() -> None:
    assert lengths("alone", "2027-03-21T01:00", "2027-03-21T06:00") == ([300, 240, 300], [300, 240, 300])
    assert lengths("exact", "2027-03-21T01:00", "2027-03-21T06:00") == ([300, 240, 300], [300, 300, 300])


def test_an_invitation_to_a_series_has_the_date_it_starts_on(
    house: stress.House, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Microsoft Graph: `startDate` must be the same as the event's `start`. 00:30 in Oslo is the day before in UTC."""
    monkeypatch.setattr(house.maker, "span", lambda **_: ("2027-10-31T00:30", "2027-10-31T02:30*"))
    monkeypatch.setattr(house.r, "random", lambda: 0.1)
    monkeypatch.setattr(house.r, "sample", lambda *_: ["outlook"])
    house.invite()
    (e,) = house.outlook.events.values()
    assert e.recurrence and e.recurrence["range"]["startDate"] == "2027-10-31" == e.start.date().isoformat()
