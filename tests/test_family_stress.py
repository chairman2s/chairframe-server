"""A small run of tools/family_stress.py, and the shortest way to each fault it found.

The big run is `uv run python tools/family_stress.py --seeds 90001-90020 --shards 4`."""

import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from family_fakes.outlook_fake import OutlookFake

from chairframe.family import google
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


# An event that was deleted may be here again after a write of ours without an answer, and only then

DINNER = {"start": "2027-05-04T17:00", "end": "2027-05-04T18:00", "tz": "Europe/Oslo", "all_day": False}


def say(h: stress.House, i: str, key: str, note: bool = True, **op: Any) -> None:
    """On the wall. Without `note` it is a fault of the program: nobody said so."""
    whole = {"id": i, "coll": "events", "key": key, **op}
    answer = h.said_here("wall", whole) if note else h.store.apply("x", [whole], tz="Europe/Oslo")[0]
    assert "error" not in answer, answer


def sync(h: stress.House, service: str, *faults: str) -> None:
    """Steps until these have happened: "write crash after", "read before"."""
    left = list(faults)

    def plan(request: httpx.Request) -> str:
        kind = "read" if request.method in ("GET", "REPORT", "PROPFIND") else "write"
        kind = "login" if "oauth2" in str(request.url) else kind
        return left.pop(0).partition(" ")[2] if left and left[0].startswith(kind) else ""

    h.ways[service].plan = plan
    for _ in range(9):
        h.safely(h.step, service)
        h.now += 70
        if not left:
            break
    h.ways[service].plan = None
    assert not left


def later(h: stress.House, *marks: str) -> None:
    """In another round: what is made and deleted in the same one is an edit, and wins."""
    h.oracle.said.clear()
    h.oracle.born.clear()
    h.oracle.exists |= set(marks)


def made_and_deleted(h: stress.House, service: str, *faults: str, n: int = 1) -> None:
    """Made on the wall, asked of the service, and deleted on the wall."""
    say(h, f"{n}a", f"wall.{n}", set={"title": f"#{n} Dinner", **DINNER})
    sync(h, service, *(faults or ["write crash after"]))
    say(h, f"{n}b", f"wall.{n}", delete=True)
    later(h, f"#{n}")


def back(h: stress.House, before: int = 0) -> str:
    """What the check has to say of #1, which is here again and must not be."""
    h.settle()
    assert "#1" in h.here()
    with pytest.raises(stress.Different) as e:
        h.check()
    assert len(h.reappeared) == before
    return "; ".join(f"{kind}: {words}" for kind, mark, words in e.value.wrong if mark == "#1")


@pytest.mark.parametrize("service", ["outlook", "apple"])
def test_back_after_a_create_without_an_answer(house: stress.House, service: str) -> None:
    made_and_deleted(house, service)
    house.settle()
    assert house.here() == {"#1"}
    house.check()
    assert [x[:2] for x in house.reappeared] == [["#1", f"{service}: a create"]]
    assert (house.here(), [p.all() for p in house.people.values()]) == (set(), [{}, {}, {}])


@pytest.mark.parametrize("service", ["google", "outlook", "apple"])
def test_back_after_a_delete_without_an_answer(house: stress.House, service: str) -> None:
    """The new title arrives late, after the delete was asked for: the event has another version since."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    say(house, "2", "wall.1", set={"title": "#1 Supper"})
    way = house.ways[service]
    sync(house, service, "write late")
    ((_, late),) = way.late
    way.late.clear()
    say(house, "3", "wall.1", delete=True)
    sync(house, service, "write crash")
    way.give(late)
    later(house, "#1")
    house.settle()
    assert house.here() == {"#1"}
    house.check()
    assert [x[:2] for x in house.reappeared] == [["#1", f"{service}: a delete"]]
    assert house.here() == set()


def test_back_with_every_write_answered(house: stress.House) -> None:
    made_and_deleted(house, "apple", "write ")
    house.settle()
    assert house.here() == set()
    say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
    assert "no write of ours without an answer explains it" in back(house)


def test_back_and_the_unanswered_write_was_of_another_event(house: stress.House) -> None:
    made_and_deleted(house, "apple", "write ")
    house.settle()
    made_and_deleted(house, "outlook", n=2)
    say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
    assert "no write of ours without an answer explains it" in back(house)


def test_back_and_not_as_it_was(house: stress.House) -> None:
    made_and_deleted(house, "outlook")
    house.settle()
    (key,) = house.store.all("events")
    say(house, "9", key, note=False, set={"title": "#1 Sunday"})
    assert "this is not what was deleted" in back(house)


def test_back_twice(house: stress.House) -> None:
    made_and_deleted(house, "outlook")
    house.settle()
    say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
    assert "double" in (words := back(house)) and "not once in each place" in words


def test_lost_after_a_create_without_an_answer(house: stress.House) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    sync(house, "outlook", "write crash after")
    house.settle()
    say(house, "2", "wall.1", note=False, delete=True)
    house.settle()
    with pytest.raises(stress.Different) as e:
        house.check()
    assert ("lost", "#1", "nobody deleted it") in e.value.wrong


def test_back_though_google_says_that_it_was_not_touched(house: stress.House, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(google, "_untouched", lambda m: False)
    made_and_deleted(house, "google")
    assert "no write of ours without an answer explains it" in back(house)


def test_back_though_the_same_id_was_refused(house: stress.House, monkeypatch: pytest.MonkeyPatch) -> None:
    """409: it is there, or was. Then the reading of it fails."""
    monkeypatch.setattr(google, "_untouched", lambda m: False)
    made_and_deleted(house, "google", "write after", "write ", "read before")
    (i,) = house.google.calendars["primary"].events
    assert i in house.ways["google"].known
    house.google._store(house.google.calendars["primary"], house.google.calendars["primary"].events[i])  # a new version
    assert "no write of ours without an answer explains it" in back(house)


@pytest.mark.parametrize("service", ["google", "outlook", "apple"])
def test_back_though_it_has_the_version_we_wanted_to_delete(house: stress.House, service: str) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    say(house, "2", "wall.1", delete=True)
    sync(house, service, "write crash")
    with house.store.transaction() as db:  # the program has forgotten which it was
        db.execute("UPDATE sync_links SET etag='x'")
    house.expire_lists(service)
    later(house, "#1")
    assert "no write of ours without an answer explains it" in back(house)


def test_back_again_after_it_was_deleted_once_more(house: stress.House, monkeypatch: pytest.MonkeyPatch) -> None:
    made_and_deleted(house, "outlook")
    house.settle()

    def settle(settle: Any = house.settle) -> None:
        settle()
        say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
        settle()

    monkeypatch.setattr(house, "settle", settle)
    with pytest.raises(stress.Different, match=r"deleted once more in .*, and still in"):
        house.check()


def test_back_in_a_later_round(house: stress.House) -> None:
    made_and_deleted(house, "outlook")
    house.settle()
    house.check()
    say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
    assert "deleted in an earlier round; it was deleted once more before" in back(house, 1)


def test_a_program_that_ignores_a_delete_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(OutlookCalendar, "delete", lambda self, remote: None)
    out = stress.family(3, 300, stress.Options(dict(KIND)), lambda line: None)
    assert out["wrong"]


def test_a_new_zone_in_google_leaves_the_dates_out_that_were(house: stress.House) -> None:
    """A series from a time that is skipped begins earlier there, on dates that are left out."""
    make(house, start="2027-03-28T02:30", end="2027-03-28T03:30", tz="Europe/Oslo", rrule="FREQ=WEEKLY")
    house.settle()
    google_ = house.people["google"]
    (e,) = google_.all().values()
    assert None in e.dates.values()
    google_.change(e, {"start": e.start, "end": e.end, "tz": e.tz, "rule": e.rule})  # type: ignore[attr-defined]
    (now,) = google_.all().values()
    assert now.dates == e.dates


def test_a_list_that_was_not_gone_through(house: stress.House) -> None:
    """Killed after the list, before the event was read in it: it does not know. Gone through: it does."""
    way = house.ways["apple"]
    for well in (False, True):
        way.rest()
        way.made["x"] = stress.Sent("create", id="x")
        way.telling.append(("listed", "x"))
        way.written()
        way.ended(well)
        way.first["x"] = "v", 5
        assert way.why_back("x", 4)[0] == ("" if well else "a create, killed while reading a list it was in")
        assert way.why_back("x", 6)[0] == ""  # deleted again after it had come back


def test_back_after_a_create_with_half_an_answer(house: stress.House) -> None:
    """iCloud says that it has the file, and not its version. Reading that fails: not one of the excused."""
    house.apple.icloud = True
    made_and_deleted(house, "apple", "write ", "read before", "write ", "read before")
    assert "our create was answered, but not with a version" in back(house)


def test_an_end_before_the_start_in_outlook_is_no_edit(house: stress.House) -> None:
    make(house, start="2027-03-21T01:15", end="2027-03-21T01:30", tz="Europe/Oslo", rrule="FREQ=WEEKLY")
    house.settle()
    there: Any = house.people["outlook"]
    (e,) = there.all().values()
    there.change_date(e, "2027-03-28", {"start": "2027-03-28T02:30", "end": "2027-03-28T03:00"})
    assert next(iter(there.all().values())).dates == {}
    there.change_date(e, "2027-03-28", {"start": "2027-03-28T02:30", "end": "2027-03-28T04:00"})
    assert [*next(iter(there.all().values())).dates] == ["2027-03-28"]
