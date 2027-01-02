"""A small run of tools/family_stress.py, and the shortest way to each fault it found.

The big run is `uv run python tools/family_stress.py --seeds 90001-90020 --shards 4`."""

import copy
import io
import itertools
import os
import shutil
import sys
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import dateutil.tz
import httpx
import pytest
from family_fakes.outlook_fake import OutlookFake

from chairframe.family import caldav, google
from chairframe.family import sync as sync_
from chairframe.family.model import Series
from chairframe.family.outlook import OutlookCalendar, Tokens

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import family_stress as stress

KIND = {"filters_uid": "1", "rewrites": "reported"}  # without the faults below that need another answer from a service
TUESDAYS = {"type": "weekly", "interval": 1, "daysOfWeek": ["tuesday"]}


@pytest.fixture(autouse=True)
def tidy(tmp_path: Path) -> Iterator[None]:
    """pytest keeps the folders of its last runs, and each of these holds a whole household."""
    yield
    stress.set_home("Europe/Oslo")
    shutil.rmtree(tmp_path, ignore_errors=True)


# With what people do every day (an event saved as it is, in other words for its zone) most households still break.
# Take the mark away when that is mended
EVERYDAY = pytest.param("0.15", marks=pytest.mark.xfail(reason="faults that are not mended yet", strict=False))


@pytest.mark.parametrize("daily", ["0", EVERYDAY])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_all_sides_end_the_same(seed: int, daily: str) -> None:
    out = stress.family(seed, 150, stress.Options(KIND | {"daily": daily}, gaps=False), lambda line: None)
    assert out["wrong"] == []
    assert sum(out["edits"].values()) >= 150


def test_a_household_with_two_of_the_services() -> None:
    out = stress.family(
        5, 100, stress.Options(KIND | {"daily": "0"}, gaps=False, services=("google", "apple")), lambda line: None
    )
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
    ((_, late, _),) = way.late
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


@pytest.mark.parametrize("so", ["as it was there", "as it was before", "changed there before the delete"])
def test_back_after_a_delete_without_an_answer_as_it_was_there(house: stress.House, so: str) -> None:
    """Changed here and deleted here before the change was sent. The delete gets no answer, and somebody saves the
    event in Apple as it is: that has the old title. Nothing else may be here again, nor what a person had said there
    since we last read it, which our delete was not meant for."""
    say(house, "1", "wall.1", set={"title": "#1 Lunch", **DINNER})
    house.settle()
    say(house, "2", "wall.1", set={"title": "#1 Dinner"})
    house.settle()
    say(house, "3", "wall.1", set={"title": "#1 Supper"})
    say(house, "4", "wall.1", delete=True)
    way, ((i, (_, text)),) = house.ways["apple"], house.apple.events().items()
    assert "#1 Dinner" in text
    sync(house, "apple", "write crash")
    assert "wall.1" in i and way.asked[i].left and way.asked[i].left.title == "#1 Dinner"
    if so != "as it was there":
        text = text.replace("#1 Dinner", "#1 Lunch")
    if so == "changed there before the delete":
        house.apple.put(text, i)
        assert way.meant(i, way.asked[i].guard) is None
        return
    house.apple.put(text, i)
    later(house, "#1")
    if so == "as it was before":
        assert "this is not what was deleted" in back(house)
        return
    house.settle()
    house.check()
    assert [x[:2] for x in house.reappeared] == [["#1", "apple: a delete, as it was when that was sent"]]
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


def killed(h: stress.House, service: str, written: bool) -> None:
    """Made on the wall and asked of the service, which answers. Then the program is killed: while it writes the answer
    down, or just after that."""
    say(h, "1a", "wall.1", set={"title": "#1 Dinner", **DINNER})
    way, was = h.ways[service], [0]

    def kill(may: bool) -> None:
        if any(x.answered for x in way.made.values()):
            was[0] = was[0] or h.store._db.total_changes
            if h.store._db.total_changes > was[0] and (h.store._depth == 0) == written:
                h.kill = lambda may: None  # type: ignore[method-assign]
                raise stress.Crash

    h.kill = kill  # type: ignore[method-assign]
    for _ in range(3):
        h.safely(h.step, service)
        h.now += 70
        if h.kill is not kill:
            break
    assert h.kill is not kill
    (sent,) = way.made.values()
    assert (sent.answered, sent.heard) == (True, written)
    say(h, "1b", "wall.1", delete=True)
    later(h, "#1")


@pytest.mark.parametrize("service", ["outlook", "apple"])
def test_back_after_it_was_killed_before_it_wrote_the_answer_down(house: stress.House, service: str) -> None:
    """Whatever it read from its own notes in between."""
    killed(house, service, written=False)
    house.settle()
    assert house.here() == {"#1"}
    house.check()
    assert [x[:2] for x in house.reappeared] == [["#1", f"{service}: a create, killed before it wrote down the answer"]]


@pytest.mark.parametrize("service", ["outlook", "apple"])
def test_back_after_it_was_killed_when_the_answer_was_written_down(house: stress.House, service: str) -> None:
    killed(house, service, written=True)
    assert house.ways[service].known
    house.settle()
    assert house.here() == set()
    say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
    assert "no write of ours without an answer explains it" in back(house)


def half(h: stress.House) -> str:
    """iCloud says that it has the file, and not its version, and nothing can be read after that. Then it is deleted on
    the wall. Its id there."""
    h.apple.icloud = True
    for s in h.services:
        h.step(s)
    say(h, "1a", "wall.1", set={"title": "#1 Dinner", **DINNER})
    h.ways["apple"].plan = lambda q: "before" if q.method != "PUT" and h.apple.events() else ""
    h.safely(h.step, "apple")
    h.ways["apple"].plan = None
    h.now += 70
    (i,) = h.apple.events()
    say(h, "1b", "wall.1", delete=True)
    later(h, "#1")
    return i


def test_half_an_answer_is_an_answer(house: stress.House) -> None:
    i, way = half(house), house.ways["apple"]
    assert way.known[i] == "our create was answered, but not with a version"
    way.first[i] = "v", house.oracle.n
    assert way.why_back(i, 0) == ("", None)


def test_deleted_after_half_an_answer(house: stress.House) -> None:
    """Reading the version fails. That its create arrived the program knows."""
    half(house)
    house.settle()
    house.check()
    assert (house.here(), house.reappeared) == (set(), [])


@pytest.mark.parametrize("guesses", [False, True])
@pytest.mark.parametrize("service", ["outlook", "apple"])
def test_a_program_that_deletes_on_a_guess_is_found(
    house: stress.House, monkeypatch: pytest.MonkeyPatch, service: str, guesses: bool
) -> None:
    """Our create gets no answer. A person deletes it there, another on the wall, and then it is put back there."""
    if guesses:
        both = sync_._Run._both
        monkeypatch.setattr(
            sync_._Run,
            "_both",
            lambda self, db, link, hub, remote, there: both(
                self, db, link, hub, replace(remote, untouched=True), there
            ),
        )

    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    sync(house, service, "write crash after")
    there = house.people[service]
    (e,) = there.all().values()
    there.told([e.id], lambda: there.remove(e))
    say(house, "2", "wall.1", delete=True)
    for s in (*house.services, *house.services):  # it reads that nothing is there
        house.step(s)
        house.now += 70
    assert house.here() == set()
    ((_, was),) = [x for x in there.trash if x[0] == e.id]
    there.told([e.id], lambda: there.restore(e.id, was))
    house.settle()
    if guesses:
        assert house.here() == set()
        with pytest.raises(stress.Different) as x:
            house.check()
        assert {w[1] for w in x.value.wrong} == {"#1"}
    else:
        assert house.here() == {"#1"}
        house.check()
        assert house.reappeared == []


# Files that go to Apple

EVENT = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:x
BEGIN:VTIMEZONE
TZID:Europe/Oslo
BEGIN:STANDARD
DTSTART:20260101T000000
TZOFFSETFROM:+0100
TZOFFSETTO:+0100
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:a
DTSTAMP:20270101T000000Z
DTSTART;TZID=Europe/Oslo:20270504T170000
DTEND;TZID=Europe/Oslo:20270504T180000
RRULE:FREQ=WEEKLY;UNTIL=20270601T215959Z
EXDATE;TZID=Europe/Oslo:20270511T170000
SUMMARY:Dinner\\, at 6
END:VEVENT
BEGIN:VEVENT
UID:a
DTSTAMP:20270101T000000Z
RECURRENCE-ID;TZID=Europe/Oslo:20270518T170000
DTSTART;VALUE=DATE:20270518
DTEND;VALUE=DATE:20270519
END:VEVENT
END:VCALENDAR
"""


@pytest.mark.parametrize(
    "old, new, words",
    [
        ("", "", ""),
        ("DTEND;TZID=Europe/Oslo:20270504T180000", "DTEND:20270504T160000Z", ""),
        ("DTSTART;TZID=Europe/Oslo", "DTSTART;TZID=", "DTSTART: TZID is empty"),
        ("DTEND;TZID=Europe/Oslo", "DTEND;TZID=America/New_York", "DTEND: its zone is not in the file"),
        ("20270504T180000", "20270504T170000", "DTEND is not later than DTSTART"),
        ("DTEND;VALUE=DATE:20270519", "DTEND;TZID=Europe/Oslo:20270518T190000", "DTEND: a date and a time"),
        ("DTEND;TZID=Europe/Oslo:20270504T180000", "DTEND:20270504T180000", "DTEND: one of the two has no zone"),
        ("VALUE=DATE:20270519", "VALUE=DATE:20270532", "DTEND: not a time as it is said to be"),
        ("EXDATE;TZID=Europe/Oslo:20270511T170000", "EXDATE;VALUE=DATE:20270511", "EXDATE: a date and a time"),
        ("20270601T215959Z", "20270601", "UNTIL is not as the start is"),
        ("UNTIL=20270601T215959Z", "COUNT=0", "not a rule"),
        ("\\,", ",", "a character that is not escaped"),
        ("SUMMARY", "SUMMARY:x\nSUMMARY", "SUMMARY twice"),
        ("DTSTAMP:20270101T000000Z\nRE", "RE", "no DTSTAMP"),
        ("UID:a\nDTSTAMP:20270101T000000Z\nRE", "UID:b\nDTSTAMP:20270101T000000Z\nRE", "other UIDs"),
        ("END:STANDARD\n", "", "do not match"),
    ],
)  # fmt: skip
def test_what_is_wrong_with_a_file(old: str, new: str, words: str) -> None:
    assert old in EVENT
    found = stress.invalid(EVENT.replace(old, new, 1).replace("\n", "\r\n"))
    assert (words in "; ".join(found)) and len(found) == bool(words)


def test_a_file_that_says_how_long_it_lasts() -> None:
    """From a time that is skipped, DTEND an hour later is the same moment. With DURATION every date has its hour."""
    head = EVENT.replace("20270504T17", "20270328T02").partition("EXDATE")[0] + "END:VEVENT\nEND:VCALENDAR\n"
    ends = head.replace("20270504T180000", "20270328T030000")
    lasts = head.replace("DTEND;TZID=Europe/Oslo:20270504T180000", "DURATION:PT1H")
    assert "DTEND is not later" in str(stress.invalid(ends.replace("\n", "\r\n")))
    assert not stress.invalid(lasts.replace("\n", "\r\n"))
    for text, want in ((ends, 0), (lasts, 60)):
        spans = stress.read_ics("x", text).spans(True).values()
        assert {b - a for a, b in spans} == {want}
    none = head.replace("DTEND;TZID=Europe/Oslo:20270504T180000\n", "").replace(
        "RRULE:FREQ=WEEKLY;UNTIL=20270601T215959Z\n", ""
    )
    e = stress.read_ics("x", none)
    assert e.start == e.end


@pytest.mark.parametrize("refused", [False, True])
def test_an_invalid_file_is_broken(house: stress.House, monkeypatch: pytest.MonkeyPatch, refused: bool) -> None:
    """And no matter that the next one is right."""
    write = caldav.ical.write
    monkeypatch.setattr(caldav.ical, "write", lambda *a: write(*a).replace("DTEND;TZID=Europe/Oslo", "DTEND;TZID="))
    if refused:
        inner = house.ways["apple"].inner
        house.ways["apple"].inner = httpx.MockTransport(
            lambda q: httpx.Response(403) if q.method == "PUT" else inner.handle_request(q)
        )
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.step("apple")
    monkeypatch.setattr(caldav.ical, "write", write)
    if refused:
        house.ways["apple"].inner = inner
        house.now += 100_000  # it is not asked for again at once
    say(house, "2", "wall.1", set={"title": "#1 Supper"})
    house.settle()
    with pytest.raises(stress.Different) as x:
        house.check()
    assert ("invalid file", "#1", "DTEND: TZID is empty (3.2.19)") in x.value.wrong


def test_one_date_of_an_all_day_series_gets_a_time_in_apple(house: stress.House) -> None:
    say(
        house,
        "1",
        "wall.1",
        set={"title": "#1 Dinner", "start": "2027-05-04", "end": "2027-05-05", "all_day": True, "rrule": "FREQ=WEEKLY"},
    )
    say(
        house,
        "2",
        "wall.1@2027-05-11",
        coll="overrides",
        set={"start": "2027-05-11T17:00", "end": "2027-05-11T18:00", "all_day": False},
    )
    house.settle()
    house.check()


def test_an_event_that_ends_when_it_starts_in_apple(house: stress.House) -> None:
    """DTEND must be later than DTSTART. Without DTEND it ends when it starts (RFC 5545, 3.6.1)."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, "end": DINNER["start"]})
    house.settle()
    house.check()


def test_an_end_before_the_start_in_outlook_is_no_edit(house: stress.House) -> None:
    make(house, start="2027-03-21T01:15", end="2027-03-21T01:30", tz="Europe/Oslo", rrule="FREQ=WEEKLY")
    house.settle()
    there: Any = house.people["outlook"]
    (e,) = there.all().values()
    there.change_date(e, "2027-03-28", {"start": "2027-03-28T02:30", "end": "2027-03-28T03:00"})
    assert next(iter(there.all().values())).dates == {}
    there.change_date(e, "2027-03-28", {"start": "2027-03-28T02:30", "end": "2027-03-28T04:00"})
    assert [*next(iter(there.all().values())).dates] == ["2027-03-28"]


# -- four disputes, each with the nearest case that is still a fault --


def split_after_a_delete(h: stress.House, service: str, **put: str) -> None:
    """Deleted on the wall, changed in a service, and split from its first date on a phone that knew neither."""
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "notes": "old", "rrule": "FREQ=WEEKLY;COUNT=5", **DINNER})
    h.settle()
    h.check()
    say(h, "2", "wall.1", delete=True)
    h.now += 60
    people = h.people[service]
    ((i, e),) = people.all().items()
    people.told([i], lambda: people.change(e, {"notes": "new"}))
    h.now += 60
    say(h, "3", "wall.1", split=DINNER["start"][:10], to="wall.2", set={"title": "#2 Party", **put})


@pytest.mark.parametrize("service", ["google", "outlook", "apple"])
def test_an_edit_of_a_deleted_event_that_was_split_since(house: stress.House, service: str) -> None:
    split_after_a_delete(house, service)
    house.settle()
    house.check()
    assert house.here() == {"#2"}
    assert [e["notes"].strip() for e in house.store.all("events").values()] == ["new"]


def test_an_edit_of_a_deleted_event_did_not_reach_the_split(
    house: stress.House, monkeypatch: pytest.MonkeyPatch
) -> None:
    merge = sync_._Run._merge

    def lose(self: Any, link: Any, key: str, hub: Any, *rest: Any) -> Any:
        return merge(self, link, key, hub, *rest) if key == link.key else hub.series

    monkeypatch.setattr(sync_._Run, "_merge", lose)
    split_after_a_delete(house, "google")
    house.settle()
    with pytest.raises(stress.Different) as e:
        house.check()
    assert [x[:2] for x in e.value.wrong] == [("edit lost to a delete", "#1")]


def test_the_split_of_a_deleted_event_has_what_nobody_said(house: stress.House) -> None:
    split_after_a_delete(house, "google", location="Hall")
    house.settle()
    say(house, "9", "wall.2", note=False, set={"notes": "other", "location": "Pool"})
    house.settle()
    with pytest.raises(stress.Different) as e:
        house.check()
    words = {(kind, mark, text.split()[0]) for kind, mark, text in e.value.wrong}
    assert {("edit lost", "#2", "notes"), ("edit lost", "#2", "location")} <= words


def ev(location: str = "", start: str = "2027-05-04", **more: Any) -> stress.Ev:
    return stress.Ev("1", "#1 Dinner", location, "", f"{start}T17:00", f"{start}T18:00", "Europe/Oslo", **more)


@pytest.mark.parametrize(
    "last, kinds", [("", []), ("Hall", ["edit lost to a delete"]), (None, ["edit lost to a delete"])]
)
def test_a_place_that_was_given_and_taken_back(last: str | None, kinds: list[str]) -> None:
    """Made here, deleted in Outlook, which had no place; meanwhile it is given one here, and is without it again."""
    o = stress.Oracle()
    o.note("hub", {"1": None}, {"1": ev()})
    o.note("outlook", {"1": ev()}, {"1": None})
    o.note("hub", {"1": ev()}, {"1": ev("Pool")})
    if last is not None:
        o.note("hub", {"1": ev("Pool")}, {"1": ev(last)})
    assert [kind for kind, *_ in o.verdict({}, set())] == kinds


@pytest.mark.parametrize("fault", ["", "shown", "time", "notes"])
def test_a_series_that_begins_on_a_cancelled_date_in_google(fault: str) -> None:
    """Google has it from the 27th, a date that is cancelled, and the others from the 4th of the next month."""
    rule = "FREQ=WEEKLY;COUNT={}"
    there = ev("", "2027-04-27", rule=rule.format(5), dates={} if fault == "shown" else {"2027-04-27": None})
    here = ev(rule=rule.format(4))
    if fault == "time":
        there.end = there.end[:11] + "19:00"
    if fault == "notes":
        there.notes = "Bring cake"
    o = stress.Oracle()
    o.exists.add("#1")
    o.note("google", {"1": None}, {"1": there})
    o.note("apple", {"1": here}, {"1": None})
    assert bool(o.verdict({}, set())) == bool(fault)


@pytest.mark.parametrize("last", ["outlook", "google", "hub"])
def test_a_new_exception_keeps_the_text_that_outlook_gave_it(last: str) -> None:
    """A date gets a time of its own between two changes of the text of its series, and has the first of them."""
    rule, own = "FREQ=WEEKLY;COUNT=5", {"start": "2027-05-11T09:00", "end": "2027-05-11T10:00", "notes": ""}
    old, new, newest = (ev(x, rule=rule) for x in ("", "Hall", "Pool"))
    moved, late = ({"2027-05-11": {"title": "#1 Dinner", "location": x, **own}} for x in ("", "Hall"))
    o = stress.Oracle()
    o.agreed = {"#1": old}
    o.note("hub", {"1": old}, {"1": new})
    o.note("outlook", {"1": old}, {"1": replace(old, dates=moved)})
    o.note(last, {"1": replace(new, dates=moved)}, {"1": replace(newest, dates=moved)})
    found = list(o._unsaid("#1", replace(newest, dates=late)))
    assert [kind for kind, *_ in found] == ([] if last == "outlook" else ["changed by nobody"])
    late["2027-05-11"]["location"] = "Club"
    assert [kind for kind, *_ in o._unsaid("#1", replace(newest, dates=late))] == ["changed by nobody"]


@pytest.mark.parametrize("what", ["kept", "lost", "taken back", "later dates"])
def test_what_a_date_had_is_back_when_a_longer_series_wins(what: str) -> None:
    """Here the series is cut short before a cancelled date, and in Apple it is made longer at the same moment."""
    five, two, six = (f"FREQ=WEEKLY;COUNT={n}" for n in (5, 2, 6))
    had: dict[str, Any] = {"2027-05-25": None}
    old, long = ev(rule=five, dates=had), ev(rule=six, dates=had)
    o = stress.Oracle()
    o.agreed = {"#1": old}
    o.note("hub", {"1": old}, {"1": ev(rule=two)})
    o.note("apple", {"1": old}, {"1": long})
    if what == "taken back":
        o.note("apple", {"1": long}, {"1": ev(rule=six)})
    if what == "later dates":
        o.stepped.add("#1")
    found = [kind for kind, *_ in o._parts("#1", long if what == "kept" else ev(rule=six))]
    assert found == (["edit lost"] if what == "lost" else [])


@pytest.mark.parametrize("got, right", [("both", True), ("no rule", False), ("the old time", False)])
def test_moved_while_outlook_had_no_rule_in_between(got: str, right: bool) -> None:
    """We take the rule off and set it again, to give cancelled dates back. In between a person moves the event."""
    old = ev(rule="FREQ=WEEKLY;COUNT=5")
    half, moved = ev(), ev(start="2027-06-02")
    o = stress.Oracle()
    o.agreed = {"#1": old}
    o.note("outlook", {"1": half}, {"1": moved})
    now = {"both": replace(moved, rule=old.rule), "no rule": moved, "the old time": old}[got]
    assert [kind for kind, *_ in o._parts("#1", now)] == ([] if right else ["edit lost"])
    o = stress.Oracle()  # but who takes the rule away means it
    o.agreed = {"#1": old}
    o.note("outlook", {"1": old}, {"1": moved})
    assert not list(o._parts("#1", moved)) and list(o._parts("#1", replace(moved, rule=old.rule)))


def killed_at_a_delete(h: stress.House, monkeypatch: pytest.MonkeyPatch) -> None:
    """The program asks Apple to delete it, and is killed while the request is on its way out."""
    say(h, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    h.settle()
    say(h, "2", "wall.1", delete=True)
    n = h.apple.rev

    handle, on_its_way = stress.Trouble.handle_request, []

    def meanwhile(name: str) -> None:
        if on_its_way[-1] == "DELETE":
            raise stress.Crash

    def request(way: Any, r: httpx.Request) -> httpx.Response:
        on_its_way.append(r.method)
        return handle(way, r)

    with monkeypatch.context() as m:
        m.setattr(stress.Trouble, "handle_request", request)
        m.setattr(h, "meanwhile", meanwhile)
        h.safely(h.step, "apple")
    assert h.apple.rev == n and h.ways["apple"].asked
    later(h, "#1")


def test_back_after_it_was_killed_at_a_delete(house: stress.House, monkeypatch: pytest.MonkeyPatch) -> None:
    killed_at_a_delete(house, monkeypatch)
    ((i, (_, text)),) = house.apple.events().items()
    house.apple.put(text, i)  # a person saved it as it was: the same as one that was put back
    house.settle()
    house.check()
    assert [x[:2] for x in house.reappeared] == [["#1", "apple: a delete"]]


def test_back_after_it_was_killed_at_a_delete_and_nobody_touched_it(
    house: stress.House, monkeypatch: pytest.MonkeyPatch
) -> None:
    killed_at_a_delete(house, monkeypatch)
    with house.store.transaction() as db:  # the program has forgotten which version it was
        db.execute("UPDATE sync_links SET etag='x'")
    house.expire_lists("apple")
    assert "no write of ours without an answer explains it" in back(house)


def test_back_after_the_first_of_two_creates_arrived_last(house: stress.House) -> None:
    """The answered one is known, and the other has the time of its own making in it (CREATED): it is not a person's."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    way = house.ways["apple"]
    sync(house, "apple", "write late", "write ")
    ((_, late, _),) = way.late
    way.late.clear()
    say(house, "2", "wall.1", delete=True)
    sync(house, "apple", "write ")
    house.now += 70
    later(house, "#1")
    way.give(late)
    house.settle()
    if not house.here():  # the program knew: then a fault of the same kind
        say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
    assert "no write of ours without an answer explains it" in back(house)


def one_instant(h: stress.House, more: dict[str, str] | None = None, early: bool = False) -> None:
    """A series is renamed on the wall. Just before our write arrives in Google, a person renames one date there."""
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=5", **DINNER})
    h.settle()
    h.check()
    say(h, "2", "wall.1", set={"title": "#1 Supper"})
    way, people, done = h.ways["google"], h.people["google"], []
    ((i, e),) = people.all().items()
    day = list(e.spans())[1]
    give = way.give

    def rename(q: httpx.Request) -> httpx.Response:
        series = q.method == "PATCH" and q.url.path.endswith(i)
        if series and not done:
            done.append(1)
            put = stress.on_that(e, day) | {"title": "#1 Party"} | (more or {})
            people.told([i], lambda: people.change_date(e, day, put))
            if early:  # it was read once more, and written over all the same
                url = str(q.url).partition("?")[0]
                done.append(give(httpx.Request("GET", url, headers={"Authorization": q.headers["Authorization"]})))
        return give(q)

    way.give = rename  # type: ignore[method-assign]
    h.settle()
    assert len(done) == 1 + early and all(x == 1 or x.is_success for x in done)


def test_one_date_renamed_in_the_same_instant(house: stress.House) -> None:
    one_instant(house)
    house.check()
    assert [x[0] for x in house.instant] == ["#1"] and "#1 Party" in house.instant[0][2]
    assert house.oracle.limits == {stress.INSTANT: 1}


def broken(h: stress.House) -> str:
    with pytest.raises(stress.Different) as e:
        h.check()
    assert h.instant == [] and not h.oracle.limits
    return "; ".join(f"{kind} {words}" for kind, _, words in e.value.wrong)


def test_one_date_renamed_one_read_earlier(house: stress.House) -> None:
    one_instant(house, early=True)
    assert "#1 Party" in broken(house)


def test_one_date_renamed_in_the_same_instant_and_its_place_lost_too(
    house: stress.House, monkeypatch: pytest.MonkeyPatch
) -> None:
    rewrite = type(house.google)._rewrite

    def more(self: Any, cal: Any, old: Any, new: Any, sent: Any, moved: bool) -> None:
        rewrite(self, cal, old, new, {**sent, "location": ""} if "summary" in sent else sent, moved)

    monkeypatch.setattr(type(house.google), "_rewrite", more)
    one_instant(house, {"location": "Hall"})
    words = broken(house)
    assert "'Hall'" in words and "#1 Party" in words


def test_one_date_renamed_in_the_same_instant_and_the_places_differ(house: stress.House) -> None:
    one_instant(house)
    people = house.people["outlook"]
    ((_, e),) = people.all().items()
    people.change_date(e, list(e.spans())[1], stress.on_that(e, list(e.spans())[1]) | {"title": "#1 Lunch"})
    words = broken(house)
    assert "#1 Lunch" in words and "#1 Party" in words


def test_one_date_renamed_in_the_same_instant_and_it_has_another_value(house: stress.House) -> None:
    one_instant(house)
    op = {"id": "9", "coll": "overrides", "key": "wall.1@2027-05-11", "set": {"title": "#1 Lunch"}}
    assert "error" not in house.store.apply("x", [op], tz="Europe/Oslo")[0]
    house.settle()
    assert "#1 Party" in broken(house)


@pytest.mark.parametrize("end, kinds", [("03:00", []), ("04:00", []), ("05:00", ["edit lost to a delete"])])
def test_a_series_whose_only_date_is_skipped_in_outlook(end: str, kinds: list[str]) -> None:
    """From two to three on the night without that hour. Outlook shows three to three; to four is what was said."""
    rule, day = "FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU;UNTIL=20270427T215959Z", "2027-03-28T"
    there = stress.Ev("1", "#1 Dinner", "", "", f"{day}02:00", f"{day}03:00", "Europe/Oslo", rule)
    here = replace(there, start=f"{day}03:00", end=day + end)
    o = stress.Oracle()
    o.note("outlook", {"1": None}, {"1": there})
    o.note("apple", {"1": here}, {"1": None})
    assert [kind for kind, *_ in o.verdict({}, set())] == kinds


DAILY = {"rrule": "FREQ=DAILY;COUNT=5"}


@pytest.mark.parametrize("what", ["place", "own place", "own time", "a cancelled date", "nothing"])
def test_changed_by_nobody(house: stress.House, what: str) -> None:
    """The same everywhere, but it is not what it was when all was last at rest, and nobody said so. Somebody did say
    another thing of the same date."""
    day, other = "wall.1@2027-05-06", "wall.1@2027-05-07"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "location": "Home", **DINNER, **DAILY})
    for op in (
        {"id": "2", "key": day, "set": {"location": "Club"}},
        {"id": "3", "key": other, "set": {"cancelled": True}},
    ):
        assert "error" not in house.said_here("wall", {"coll": "overrides", **op})
    house.settle()
    house.check()
    assert "error" not in house.said_here(
        "wall", {"id": "4", "coll": "overrides", "key": day, "set": {"title": "#1 Party"}}
    )
    fault = {"place": ("events", "wall.1", {"location": "Shop"}), "own place": ("overrides", day, {"location": "Home"}),
             "own time": ("overrides", "wall.1@2027-05-08", {"start": "2027-05-08T19:00", "end": "2027-05-08T20:00"}),
             "a cancelled date": ("overrides", other, {"cancelled": False})}.get(what)  # fmt: skip
    if fault:
        coll, key, put = fault
        (answer,) = house.store.apply("x", [{"id": "5", "coll": coll, "key": key, "set": put}], tz="Europe/Oslo")
        assert "error" not in answer
    house.settle()
    if not fault:
        house.check()
        assert sum(house.oracle.silent.values())
        return
    with pytest.raises(stress.Different) as e:
        house.check()
    assert "changed by nobody" in {kind for kind, *_ in e.value.wrong}


def test_moving_a_series_changes_its_dates(house: stress.House) -> None:
    """Nobody spoke of the single date, but of the series: that is no change by nobody."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    house.settle()
    house.check()
    op = {"id": "2", "coll": "overrides", "key": "wall.1@2027-05-06", "set": {"title": "#1 Party", "location": "Club"}}
    assert "error" not in house.said_here("wall", op)
    house.settle()
    house.check()
    say(house, "3", "wall.1", set={"location": "Club"})
    house.settle()
    house.check()
    say(house, "4", "wall.1", set={"start": "2027-05-09T17:00", "end": "2027-05-09T18:00"})
    house.settle()
    house.check()


def killed_before_a_delete(h: stress.House, service: str, saved: bool) -> str:
    """Killed just after it saved that it is about to delete the event there, or while it saves that. The request was
    never sent. Then a person saves the event as it is."""
    say(h, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    h.settle()
    say(h, "2", "wall.1", delete=True)
    way, sent = h.ways[service], []
    way.plan = lambda q: sent.append(q.method) or ""  # type: ignore[func-returns-value]

    def kill(may: bool) -> None:
        if way.deleting and h.row(service, way.deleting[0]) != way.deleting[1] and (h.store._depth == 0) == saved:
            h.kill = lambda may: None  # type: ignore[method-assign]
            raise stress.Crash

    h.kill = kill  # type: ignore[method-assign]
    h.safely(h.step, service)
    way.plan = None
    assert h.kill is not kill and "DELETE" not in sent
    later(h, "#1")
    ((i, _),) = h.people[service].all().items()
    return i


@pytest.mark.parametrize("service", ["google", "apple"])
def test_back_after_it_was_killed_before_a_delete(house: stress.House, service: str) -> None:
    i = killed_before_a_delete(house, service, saved=True)
    if service == "apple":
        house.apple.put(house.apple.events()[i][1], i)
    else:
        house.google._store(house.google.calendars["primary"], house.google.calendars["primary"].events[i])
    house.settle()
    house.check()
    assert [x[:2] for x in house.reappeared] == [["#1", f"{service}: a delete"]]


def test_back_after_it_was_killed_before_a_delete_and_nobody_touched_it(house: stress.House) -> None:
    killed_before_a_delete(house, "apple", saved=True)
    with house.store.transaction() as db:  # the program has forgotten which version it was
        db.execute("UPDATE sync_links SET etag='x'")
    house.expire_lists("apple")
    assert "no write of ours without an answer explains it" in back(house)


def test_back_after_it_was_killed_before_it_saved_a_delete(house: stress.House) -> None:
    """It knows that it asked for nothing."""
    i = killed_before_a_delete(house, "apple", saved=False)
    house.apple.put(house.apple.events()[i][1], i)
    house.settle()
    assert house.here() == set()
    say(house, "9", "wall.9", note=False, set={"title": "#1 Dinner", **DINNER})
    assert "no write of ours without an answer explains it" in back(house)


# -- what the check was silent about -----------------------------------------------------------------------------------


def verdict(h: stress.House) -> list[tuple[str, str]]:
    """What the look finds, as (kind, words)."""
    try:
        h.check()
    except stress.Different as e:
        return [(kind, words) for kind, _, words in e.wrong]
    return []


def there(h: stress.House, service: str) -> tuple[Any, Any]:
    p = h.people[service]
    ((_, e),) = p.all().items()
    return p, e


_FAULTS = itertools.count(1)


def by_nobody(h: stress.House, coll: str, key: str, **op: Any) -> None:
    """What a fault in the program would do."""
    # Each has an id of its own: after one that found nothing to do the store is where it was, and would take the next
    # for the same one, sent twice
    new = f"x{next(_FAULTS)}"
    (answer,) = h.store.apply("x", [{"id": new, "coll": coll, "key": key, **op}], tz="Europe/Oslo")
    assert "error" not in answer, answer


@pytest.mark.parametrize("fault", [False, True])
@pytest.mark.parametrize("service", stress.SERVICES)
def test_put_back_what_we_had_deleted_there(house: stress.House, service: str, fault: bool) -> None:
    """Deleted here, so by us in the service too, and there a person puts it back: it stays."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    say(house, "2", "wall.1", delete=True)
    house.settle()
    p = house.people[service]
    ((i, was),) = p.trash
    assert list(p.ours) == [i]
    p.told([i], lambda: p.restore(i, was))
    assert house.oracle.put_back.keys() == {"#1"} and not p.ours
    if fault:
        p.remove(p.one(i))
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["lost"] * fault


@pytest.mark.parametrize("other", ["", "wall", "outlook"])
def test_put_back_before_we_had_read_that_it_was_gone(house: stress.House, other: str) -> None:
    """It may go again only if it had been deleted elsewhere too, and that is counted."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "apple")
    p.told([e.id], lambda: p.remove(e))
    if other == "wall":
        say(house, "2", "wall.1", delete=True)
    elif other:
        q, x = there(house, other)
        q.told([x.id], lambda: q.remove(x))
    i, was = p.trash.pop()
    p.told([i], lambda: p.restore(i, was))
    assert "#1" in house.oracle.early and not house.oracle.put_back
    p.remove(p.one(i))  # the fault, or not: what was deleted elsewhere is deleted here too
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ([] if other else ["lost"])
    where = {"": {}, "wall": {"in apple, deleted here too": 1}, "outlook": {"in apple, deleted in outlook too": 1}}
    assert house.oracle.again == where[other]


@pytest.mark.parametrize("stamps", ["earlier", "same", "later"])
def test_when_google_says_a_series_and_its_dates_were_changed(tmp_path: Path, stamps: str) -> None:
    h = stress.House(tmp_path, 1, stress.Options({**KIND, "rewrites": "local", "stamps": stamps}))
    h.trouble, h.quiet = 0.0, True
    say(h, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    by_nobody(h, "overrides", "wall.1@2027-05-06", set={"title": "#1 Party"})
    h.settle()
    p, e = there(h, "google")
    p.told(
        [e.id],
        lambda: p.change(e, {"start": "2027-05-04T20:00", "end": "2027-05-04T21:00", "tz": e.tz, "rule": e.rule}),
    )
    (date,), (series,) = (
        [x["updated"] for x in h.google.calendars["primary"].events.values() if ("recurringEventId" in x) == one]
        for one in (True, False)
    )
    assert (series < date, series == date, series > date) == tuple(stamps == x for x in ("earlier", "same", "later"))
    assert h.setting["stamps"] == stamps and h.google.rewrites == "local"
    h.store.close()


def test_a_date_nobody_spoke_of_in_the_round_its_series_is_made(house: stress.House) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    by_nobody(house, "overrides", "wall.1@2027-05-06", set={"location": "Club"})
    house.settle()
    ((kind, words),) = verdict(house)
    assert kind == "changed by nobody" and "2027-05-06 location" in words and "; made;" in words


@pytest.mark.parametrize("fault", [False, True])
def test_a_date_of_a_series_that_is_moved(house: stress.House, fault: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    by_nobody(house, "overrides", "wall.1@2027-05-06", set={"location": "Club"})
    house.settle()
    house.oracle.new_round()
    house.oracle.agreed = {"#1": stress.read_hub(house.store, "wall.1")}  # type: ignore[dict-item]
    house.oracle.exists = {"#1"}
    say(house, "2", "wall.1", set={"start": "2027-05-04T20:00", "end": "2027-05-04T21:00"})
    if fault:
        by_nobody(house, "overrides", "wall.1@2027-05-06", delete=True)
    house.settle()
    found = verdict(house)
    assert [kind for kind, _ in found] == ["changed by nobody"] * fault
    assert house.oracle.silent["of a series that was moved"] or fault


def two_say(h: stress.House, here: dict[str, Any], in_google: dict[str, Any], day: str = "") -> None:
    say(h, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    h.settle()
    h.check()
    coll, key = ("overrides", f"wall.1@{day}") if day else ("events", "wall.1")
    assert "error" not in h.said_here("wall", {"id": "2", "coll": coll, "key": key, "set": here})
    p, e = there(h, "google")
    if day:
        p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | in_google))
    else:
        p.told([e.id], lambda: p.change(e, in_google))
    h.settle()


@pytest.mark.parametrize("day", ["", "2027-05-06"])
@pytest.mark.parametrize("part", ["title", "location", "notes", "time"])
def test_two_say_another_thing_and_it_is_a_third(house: stress.House, part: str, day: str) -> None:
    """Which of the two holds is not for this check, but it is one of them."""

    def value(k: int) -> dict[str, Any]:
        if part != "time":
            return {part: f"#1 number {k}"}
        d = day or "2027-05-04"
        return {"start": f"{d}T1{k}:00", "end": f"{d}T1{k}:30"}

    more = {"tz": "Europe/Oslo", "rule": "FREQ=DAILY;COUNT=5"} if part == "time" and not day else {}
    two_say(house, value(1), value(2) | more, day)
    assert not verdict(house) and house.oracle.judged
    house.oracle.said, house.oracle.exists = house.last_said, {"#1"}  # the same round once more, with a third
    by_nobody(house, "overrides" if day else "events", f"wall.1@{day}" if day else "wall.1", set=value(3))
    house.settle()
    assert "nobody's value" in {kind for kind, _ in verdict(house)}


def test_two_change_a_series_and_it_has_something_of_both(house: stress.House) -> None:
    """The time from one and the rule from the other: nobody said both, and it is right."""
    google = {"start": "2027-05-04T17:00", "end": "2027-05-04T18:00", "tz": "Europe/Oslo", "rule": "FREQ=DAILY;COUNT=3"}
    two_say(house, {"start": "2027-05-04T20:00", "end": "2027-05-04T21:00"}, google)
    e = stress.read_hub(house.store, "wall.1")
    assert e and (e.start, len(e.spans())) == ("2027-05-04T20:00", 3)
    assert not verdict(house) and house.oracle.judged["time"] == 1


@pytest.mark.parametrize("service", stress.SERVICES)
def test_what_is_no_part_of_a_calendar_here_stays(house: stress.House, service: str) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    p, e = there(house, service)
    bare = p.more(e.id)
    p.dress(e.id)
    p.worn[e.id] = worn = p.more(e.id)
    assert worn != bare
    say(house, "2", "wall.1", set={"title": "#1 Party"})
    house.settle()
    assert not verdict(house) and p.more(e.id) == worn
    for _ in range(9):  # something else than that
        p.dress(e.id)
        if p.more(e.id) != worn:
            break
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["taken away"]


@pytest.mark.parametrize("fault", [False, True])
def test_whose_an_event_is(house: stress.House, fault: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "people": ["ada"], **DINNER})
    house.settle()
    p, e = there(house, "google")
    p.told([e.id], lambda: p.change(e, {"title": "#1 Party"}))
    if fault:
        by_nobody(house, "events", "wall.1", set={"people": []})
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["taken away"] * fault


@pytest.mark.parametrize(
    "rule, right", [("", False), ("FREQ=DAILY;COUNT=5", False), ("FREQ=MONTHLY;BYMONTHDAY=4,9", True)]
)
def test_the_program_says_that_it_does_not_fit(house: stress.House, rule: str, right: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": rule, **DINNER})
    house.settle()
    if not right:
        with house.store.transaction() as db:
            db.execute("UPDATE sync_links SET why='no' WHERE account=?", (house.accounts["outlook"],))
    hub = [stress.read_hub(house.store, "wall.1")]
    with house.store.transaction() as db:
        rows = db.execute("SELECT key, remote_id, why FROM sync_links WHERE why != ''").fetchall()
    assert rows
    found = house.set_aside([(k, "outlook", i, why) for k, i, why in rows], hub)
    assert [kind for kind, *_ in found] == ([] if right else ["set aside"])


@pytest.mark.parametrize("put", [{"notes": "one two"}, {"tz": "Europe/Berlin"}])
def test_the_same_but_not_to_the_letter(house: stress.House, put: dict[str, str]) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "notes": "one\ntwo", "tz": "Europe/Oslo", **DINNER})
    house.settle()
    house.check()
    by_nobody(house, "events", "wall.1", set=put)
    house.settle()
    ((kind, words),) = verdict(house)
    assert kind == "changed by nobody" and "to the letter" in words


def test_an_invitation_that_is_nowhere_any_more(house: stress.House) -> None:
    house.invite()
    house.settle()
    house.check()
    (key,) = house.store.all("events")
    by_nobody(house, "events", key, delete=True)
    house.settle()
    assert "lost" in {kind for kind, _ in verdict(house)}


def test_an_edit_here_that_did_nothing(house: stress.House, monkeypatch: pytest.MonkeyPatch) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    apply = house.store.apply

    def forgets(who: str, ops: list[Any], **more: Any) -> Any:
        ops[0]["set"].pop("location", None)
        return apply(who, ops, **more)

    monkeypatch.setattr(house.store, "apply", forgets)
    with pytest.raises(stress.Broken, match="not done"):
        say(house, "2", "wall.1", set={"title": "#1 Party", "location": "Club"})


def test_a_series_at_another_hour_than_said(house: stress.House) -> None:
    """As long as said and on the same dates. That was taken for a series whose first dates were cancelled."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    house.settle()
    house.check()
    say(house, "2", "wall.1", set={"start": "2027-05-04T20:00", "end": "2027-05-04T21:00"})
    by_nobody(house, "events", "wall.1", set={"start": "2027-05-04T22:00", "end": "2027-05-04T23:00"})
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["edit lost"]


@pytest.mark.parametrize("day", ["", "2027-05-06"])
@pytest.mark.parametrize("wait", [60, 7200])
def test_the_newer_of_two_edits_holds(house: stress.House, day: str, wait: int) -> None:
    """Not judged when they are so near each other that the clocks of the two may say another order."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "location": "Home", **DINNER, **DAILY})
    house.settle()
    house.check()
    coll, key = ("overrides", f"wall.1@{day}") if day else ("events", "wall.1")
    assert "error" not in house.said_here("wall", {"id": "2", "coll": coll, "key": key, "set": {"location": "Club"}})
    house.now += wait
    p, e = there(house, "google")
    if day:
        p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | {"location": "Pool"}))
    else:
        p.told([e.id], lambda: p.change(e, {"location": "Pool"}))
    house.settle()
    assert not verdict(house)
    house.oracle.said, house.oracle.exists = house.last_said, {"#1"}
    by_nobody(house, coll, key, set={"location": "Club"})
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["an older one won"] * (wait > 900)


@pytest.mark.parametrize("fault", [False, True])
def test_a_date_that_its_series_reaches_again(house: stress.House, fault: bool) -> None:
    """What was said of it before may come back with it. That it is cancelled may not, if nobody ever said that."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    house.settle()
    house.check()
    say(house, "2", "wall.1", set={"rrule": "FREQ=DAILY;COUNT=2"})
    house.settle()
    house.check()
    say(house, "3", "wall.1", set={**DINNER, "start": "2027-05-04T16:00", **DAILY})
    if fault:
        by_nobody(house, "overrides", "wall.1@2027-05-07", set={"cancelled": True})
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["changed by nobody"] * fault


@pytest.mark.parametrize("fault", [False, True])
def test_a_series_gets_another_zone_and_a_date_keeps_its_time(house: stress.House, fault: bool) -> None:
    """The date had a time of its own. Whether it stays at that moment or at that hour is for the one who says it."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    at = {"start": "2027-05-06T07:30", "end": "2027-05-06T08:30"}
    by_nobody(house, "overrides", "wall.1@2027-05-06", set=at)
    house.settle()
    house.oracle.new_round()
    house.oracle.agreed = {"#1": stress.read_hub(house.store, "wall.1")}  # type: ignore[dict-item]
    house.oracle.exists = {"#1"}
    say(house, "2", "wall.1", set={"start": "2027-05-04T20:00", "end": "2027-05-04T21:00"})
    if fault:  # 07:30 in Oslo, as London has it
        by_nobody(house, "overrides", "wall.1@2027-05-06", set={"start": "2027-05-06T06:30", "end": "2027-05-06T07:30"})
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["changed by nobody"] * fault


@pytest.mark.parametrize("follows", ["0", "1"])
def test_outlook_says_when_a_date_was_changed(tmp_path: Path, follows: str) -> None:
    """Also when the series has no new version from it. Else the older of two edits holds."""
    h = stress.House(tmp_path, 1, stress.Options({**KIND, "master_follows": follows}))
    h.trouble, h.quiet, day = 0.0, True, "2027-05-06"
    say(h, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    h.settle()
    h.check()
    h.now += 7200
    op = {"id": "2", "coll": "overrides", "key": f"wall.1@{day}", "set": {"title": "#1 Older"}}
    assert "error" not in h.said_here("wall", op)
    h.now += 7200
    p, e = there(h, "outlook")
    p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | {"title": "#1 Newer"}))
    h.settle()
    assert not verdict(h)
    assert stress.read_hub(h.store, "wall.1").dates[day]["title"] == "#1 Newer"  # type: ignore[index, union-attr]
    h.store.close()


@pytest.mark.parametrize("service", stress.SERVICES)
def test_somebody_saves_the_event_that_our_write_is_on_its_way_to(tmp_path: Path, service: str) -> None:
    """And if our writes did not say which version they are of, it is seen. Google keeps what a PATCH leaves out."""
    seen = set()
    for guarded in (True, False):
        h = stress.House(tmp_path / f"{guarded}", 1, stress.Options({**KIND, "if_match": "1", "amid": "0"}))
        h.trouble, h.quiet = 0.0, True
        say(h, "1", "wall.1", set={"title": "#1 Dinner", "location": "Home", **DINNER})
        h.settle()
        h.check()
        say(h, "2", "wall.1", set={"title": "#1 Party"})
        way, p = h.ways[service], h.people[service]
        old = way.pass_on

        def bare(q: Any, old: Any = old) -> Any:
            if q.method == "PUT":
                q.headers.pop("If-Match", None)
            return old(q)

        if not guarded:
            way.pass_on = bare  # type: ignore[method-assign]
        h.quiet, h.amid, act = False, 1.0, p.act
        h.meanwhile = lambda name: None  # type: ignore[method-assign]

        def once(e: Any, x: float, n: int, h: Any = h, p: Any = p) -> None:
            h.amid = 0.0
            p.told(
                [e.id],
                lambda: p.change(e, {"notes": "theirs", "start": e.start, "end": e.end, "tz": e.tz, "rule": ""}),
            )

        p.act = once  # type: ignore[method-assign]
        h.step(service)
        p.act, h.quiet = act, True
        h.settle()
        assert h.counts["edits of the very event that a write of ours was on its way to"] == 1
        if verdict(h):
            seen.add(guarded)
        h.store.close()
    assert seen == ({False} if service == "apple" else set())


@pytest.mark.parametrize("fault", [False, True])
def test_a_date_that_one_cancels_and_another_edits_later_stays(house: stress.House, fault: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, **DAILY})
    house.settle()
    house.check()
    day = "2027-05-06"
    op = {"id": "2", "coll": "overrides", "key": f"wall.1@{day}", "set": {"cancelled": True}}
    assert "error" not in house.said_here("wall", op)
    p, e = there(house, "google")
    p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | {"title": "#1 Party"}))
    house.settle()
    if fault:
        by_nobody(house, "overrides", f"wall.1@{day}", set={"cancelled": True})
        house.settle()
    assert [kind for kind, _ in verdict(house)] == ["cancelled over an edit"] * fault


def test_a_last_day_said_another_way_with_the_same_dates(house: stress.House) -> None:
    """No date is another for it, but a person did say it."""
    rule = "FREQ=WEEKLY;BYDAY=TU;UNTIL=202705{}T215959Z"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": rule.format(19), **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "apple")
    p.told([e.id], lambda: p.change(e, {"start": e.start, "end": e.end, "tz": e.tz, "rule": rule.format(20)}))
    house.settle()
    assert not verdict(house)


def test_a_date_loses_its_place_and_a_person_then_moves_it(house: stress.House) -> None:
    """A write of ours that stops halfway leaves the date bare, and a person gives it another time as it is: nobody took
    its place away."""
    day, key = "2027-05-06", "wall.1@2027-05-06"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "location": "Home", **DINNER, **DAILY})
    op = {"id": "2", "coll": "overrides", "key": key, "set": {"location": "Club"}}
    assert "error" not in house.said_here("wall", op)
    house.settle()
    house.check()
    p, e = there(house, "outlook")
    p.o.events[e.id].singles.clear()
    (e,) = p.all().values()
    at = {"start": f"{day}T07:00", "end": f"{day}T07:30"}
    p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | at))
    house.settle()
    assert "changed by nobody" in {kind for kind, _ in verdict(house)}


@pytest.mark.parametrize("fault", [False, True])
@pytest.mark.parametrize("how", ["write after", "write crash after"])
def test_put_back_after_a_delete_that_got_no_answer(house: stress.House, how: str, fault: bool) -> None:
    """Our delete was done, and the program has no word of it. What a person puts back then has to stay."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    say(house, "2", "wall.1", delete=True)
    way, p = house.ways["apple"], house.people["apple"]
    way.plan = lambda q: how.partition(" ")[2] if q.method == "DELETE" and p.all() else ""
    house.safely(house.step, "apple")
    way.plan = None
    ((i, was),) = p.trash
    p.told([i], lambda: p.restore(i, was))
    assert "#1" in house.oracle.put_back
    if fault:
        p.remove(p.one(i))
        say(house, "3", "wall.1", note=False, delete=True)
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["lost"] * fault


def test_a_delete_that_came_late_is_no_such_case(house: stress.House) -> None:
    """The program had seen it there after it asked: then another version may be an edit of one that was there."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    say(house, "2", "wall.1", delete=True)
    way = house.ways["apple"]
    way.plan = lambda q: "before" if q.method == "DELETE" else ""
    house.safely(house.step, "apple")
    (i,) = way.asked
    assert way.unheard(i, house.oracle.deleted["#1"], {})
    house.expire_lists("apple")
    house.now += 3600
    sent, heard = way.sent, []

    def asks_again(q: httpx.Request) -> Any:
        if q.method == "DELETE":
            heard.append(way.unheard(i, house.oracle.deleted["#1"], {}))
        return sent(q)

    way.sent = asks_again  # type: ignore[method-assign]
    house.safely(house.step, "apple")
    assert heard and not any(heard[:1])


WEEKS = "FREQ=WEEKLY;UNTIL=20270{}T215959Z"


def cut_short(h: stress.House, **own: Any) -> str:
    """One date has something of its own, and then the series ends before it. All at rest."""
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    op = {"id": "2", "coll": "overrides", "key": "wall.1@2027-06-01", "set": own}
    assert "error" not in h.said_here("wall", op)
    h.settle()
    h.check()
    say(h, "3", "wall.1", set={"rrule": WEEKS.format("520")})
    h.settle()
    h.check()
    return "wall.1@2027-06-01"


@pytest.mark.parametrize("own", [{"title": "#1 Party"}, {"cancelled": True}])
@pytest.mark.parametrize("fault", [False, True])
def test_what_a_date_had_is_there_when_the_series_goes_on(house: stress.House, own: Any, fault: bool) -> None:
    key = cut_short(house, **own)
    assert house.oracle.asleep.keys() == {("#1", "2027-06-01")}
    if fault:
        by_nobody(house, "overrides", key, delete=True)
    say(house, "4", "wall.1", set={"rrule": WEEKS.format("630")})
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["changed by nobody"] * fault


def test_a_date_that_comes_back_cancelled_was_not_cancelled_by_who_let_the_series_go_on(house: stress.House) -> None:
    key = cut_short(house, title="#1 Party")
    by_nobody(house, "overrides", key, set={"title": "#1 Party", "cancelled": True})
    say(house, "4", "wall.1", set={"rrule": WEEKS.format("630")})
    house.settle()
    assert [kind for kind, _ in verdict(house)] == ["changed by nobody"]


@pytest.mark.parametrize("fault", [False, True])
def test_an_edit_of_a_date_that_the_series_has_left_out_is_kept(house: stress.House, fault: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    say(house, "2", "wall.1", set={"rrule": WEEKS.format("520")})
    p, e = there(house, "apple")
    day = "2027-06-01"
    p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | {"title": "#1 Party"}))
    house.settle()
    if fault:
        by_nobody(house, "overrides", f"wall.1@{day}", delete=True)
    house.oracle.stored = {"#1": house.store.overrides("wall.1")}
    assert [kind for kind, _ in verdict(house)] == ["edit lost"] * fault


@pytest.mark.parametrize("service", stress.SERVICES)
def test_only_another_last_day(house: stress.House, service: str) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    for last, n in (("2027-05-18", 3), ("", 9)):
        p, e = there(house, service)
        rule = "FREQ=WEEKLY" + (f";UNTIL={last.replace('-', '')}T" if last else "")
        put = {"start": e.start, "end": e.end, "tz": e.tz, "rule": rule, "until": last}
        p.told([e.id], lambda p=p, e=e, put=put: p.change(e, put))
        house.settle()
        house.check()
        (now,) = house.people["apple"].all().values()
        assert len(now.spans()) == n if last else len(now.spans()) > n


def test_an_end_beyond_the_years_looked_at_is_an_edit(house: stress.House) -> None:
    """The wall deletes a yearly event, and in Google somebody lets it go on for good: the edit wins."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=YEARLY;COUNT=30", **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "google")
    put = {"start": e.start, "end": e.end, "tz": e.tz, "rule": "FREQ=YEARLY", "until": ""}
    p.told([e.id], lambda: p.change(e, put))
    assert house.oracle.unshown == {"#1": {"google"}}
    say(house, "2", "wall.1", delete=True)
    house.settle()
    assert "#1" in house.here() and not verdict(house)


def test_a_text_of_an_event_in_two_calendars_that_nobody_wrote(house: stress.House) -> None:
    e = stress.Ev("", "#1 Invitation", "School", "", "2027-05-04T17:00", "2027-05-04T18:00", "Europe/Oslo")
    house.oracle.shared.add("#1")
    house.land("google", e, "1@example.org")
    house.settle()
    assert not verdict(house)
    (key,) = house.store.all("events")
    by_nobody(house, "events", key, set={"location": "Elsewhere"})
    assert "nobody's value" in {kind for kind, _ in verdict(house)}


def strip(p: Any, i: str, had: Any, bare: Any) -> None:
    """What a program would leave that does not take the alarm along. So this needs no program with that fault."""
    if p.more(i) != had:
        return
    if p.name == "google":
        p.g.calendars["primary"].events[i].update(bare)
    elif p.name == "outlook":
        p.o.events[i].data.update(bare)
    else:
        text = p.h.apple.events()[i][1]
        for x in had.elements():
            text = text.replace(x + "\r\n", "", 1)
        p.h.apple.put(text, i)
    assert p.more(i) == bare


def carry(p: Any, old: Any, new: str) -> None:
    """What a program would do that takes the alarm along: the same is in the new event, and no person put it there."""
    if p.name == "google":
        p.g.person.edit(new, **{k: v for k, v in old.items() if v is not None})
    elif p.name == "outlook":
        p.o.events[new].data.update(old)
    else:
        text = p.h.apple.events()[new][1]
        p.h.apple.put(text.replace("END:VEVENT", "\r\n".join([*old.elements(), "END:VEVENT"]), 1), new)


@pytest.mark.parametrize("how", ["lost", "carried", "counted", "just before"])
@pytest.mark.parametrize("act", ["undo", "undone later", "edit elsewhere", "later dates"])
@pytest.mark.parametrize("service", stress.SERVICES)
def test_made_again_without_its_alarm(tmp_path: Path, service: str, act: str, how: str) -> None:
    fixed = {**KIND, "if_match": "0"} | ({"dressed": "0"} if how == "counted" else {})
    h = stress.House(tmp_path, 1, stress.Options(fixed))
    h.trouble, h.quiet = 0.0, True
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=8", **DINNER})
    h.settle()
    h.check()
    p, e = there(h, service)
    bare = p.more(e.id)
    while p.more(e.id) == bare:
        p.dress(e.id)
    p.worn[e.id] = had = p.more(e.id)
    h.settle()
    if how != "just before":
        h.check()
    if act == "edit elsewhere":
        q, f = there(h, next(x for x in stress.SERVICES if x != service))
        q.told([f.id], lambda: q.change(f, {"location": "Club"}))
    if act == "later dates":
        say(h, "2", "wall.1", split="2027-05-18", to="wall.2", set={"title": "#2 Cup"})
    else:
        say(h, "2", "wall.1", delete=True)
        h.step(service)
        assert not p.all()
        if act == "undone later":
            h.settle()
            h.check()
        if act.startswith("undo"):
            say(h, "3", "wall.1", set={"title": "#1 Dinner"})
    h.settle()
    (new,) = [x.id for x in p.all().values() if x.mark == ("#2" if act == "later dates" else "#1")]
    if how == "carried":
        if p.more(new) != had:
            carry(p, had, new)
        h.settle()
        assert p.more(new) == had
    else:
        strip(p, new, had, bare)
    # In Outlook without If-Match, and with a split, the program may not have read what was given a moment before
    unread = how == "just before" and (act == "later dates" or service == "outlook")
    faults = [w for _, w in verdict(h)]
    if how in ("carried", "counted") or unread:
        assert not faults
    else:
        assert len(faults) == 1 and "made " in faults[0]
    lost = sum(n for k, n in h.counts.items() if "WITHOUT the alarm" in k)
    assert lost == (how != "carried" and not unread)
    assert sum("not judged" in k for k, n in h.counts.items() if k.startswith("made") and n) == unread


def test_another_alarm_after_the_split_is_not_judged(house: stress.House) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=8", **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "google")
    for color in ("3", "4"):
        p.told([e.id], lambda c=color: p.g.person.edit(e.id, colorId=c))
        if color == "3":
            house.settle()
            house.check()
            say(house, "2", "wall.1", split="2027-05-18", to="wall.2", set={"title": "#2 Cup"})
            assert p.passed.keys() == {"#2"}
    assert not p.passed


@pytest.mark.parametrize("lost", [False, True])
def test_a_date_there_before_two_splits_here(house: stress.House, lost: bool) -> None:
    """Who changes the date there has heard of neither. It is the third event's by now, and has what they gave it."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=12", **DINNER})
    day = list(stress.read_hub(house.store, "wall.1").spans())[6]
    own = {"start": f"{day}T12:00", "end": f"{day}T13:00"}
    house.said_here("wall", {"id": "2", "coll": "overrides", "key": f"wall.1@{day}", "set": own})
    house.settle()
    assert not verdict(house)
    p, e = there(house, "google")
    new = {"start": f"{day}T20:00", "end": f"{day}T21:00"}
    p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | new))
    days = list(e.spans())
    say(house, "3", "wall.1", split=days[2], to="wall.2", set={"title": "#2 Cup"})
    say(house, "4", "wall.2", split=days[4], to="wall.3", set={"title": "#3 Tea"})
    house.settle()
    assert not verdict(house)
    if lost:
        by_nobody(house, "overrides", f"wall.3@{day}", set={"start": f"{day}T22:00", "end": f"{day}T23:00"})
        house.settle()
        assert verdict(house)


LAST_OF = "BYMONTHDAY=28,29,30;BYSETPOS=-1;COUNT=12"
WORKDAY = "BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=12"


@pytest.mark.parametrize(
    ("first", "rule", "on", "to", "new", "fine"),
    [
        # The 31st: it ends in January 2029 as before, whatever it is written with
        ("2027-10-31", "COUNT=10", "2029-01-31", "2029-01-30", ("2027-10-30", "COUNT=15"), True),
        ("2027-10-31", "COUNT=10", "2029-01-31", "2029-01-30", ("2027-10-30", "UNTIL=20290131"), True),
        ("2027-10-31", "COUNT=10", "2029-01-31", "2029-01-30", ("2027-10-30", "COUNT=10"), False),
        ("2027-10-31", "COUNT=10", "2027-10-31", "2027-10-30", ("2027-10-30", "COUNT=10"), False),
        ("2027-10-31", "COUNT=10", "2029-01-31", "2029-02-01", ("2027-11-01", "COUNT=16"), True),
        ("2027-10-31", "COUNT=10", "2027-10-31", "2027-10-30", None, False),
        # The last of 28, 29 and 30: the new day, in the same form
        ("2027-10-30", LAST_OF, "2028-02-29", "2028-02-28", ("2027-10-28", "BYMONTHDAY=28;COUNT=12"), True),
        ("2027-10-30", LAST_OF, "2027-10-30", "2027-10-31",
         ("2027-10-31", "BYMONTHDAY=28,29,30,31;BYSETPOS=-1;COUNT=12"), True),
        ("2027-10-30", LAST_OF, "2027-10-30", "2027-10-31", ("2027-10-31", "COUNT=12"), False),
        ("2027-10-30", LAST_OF, "2027-10-30", "2027-10-29", ("2027-10-30", LAST_OF), False),
        # The last day of work: refused, and nothing of it is done
        ("2027-10-29", WORKDAY, "2027-10-29", "2027-10-28", None, True),
        ("2027-10-29", WORKDAY, "2027-10-29", "2027-10-28", ("2027-10-29", WORKDAY), False),
        ("2027-10-29", WORKDAY, "2027-10-29", "2027-10-28", ("2027-10-28", WORKDAY), False),
        ("2027-10-29", WORKDAY, "2027-11-30", "2027-11-30", ("2027-10-29", WORKDAY), True),
    ],
)  # fmt: skip
def test_all_dates_to_another_day(
    house: stress.House, monkeypatch: pytest.MonkeyPatch, first: str, rule: str, on: str, to: str, new: Any, fine: bool
) -> None:
    """`new` is what the program makes of it: the first date and the rule. None: it says no."""
    put = {"title": "#1 Dinner", "start": f"{first}T10:00", "end": f"{first}T11:00", "tz": "Europe/Oslo"}
    say(house, "1", "wall.1", set={**put, "all_day": False, "rrule": f"FREQ=MONTHLY;{rule}"})
    apply = house.store.apply

    def made(who: str, ops: Any, **kind: Any) -> Any:
        if new is None:
            return [{"id": "2", "error": "no", "code": "no"}]
        put = {"start": f"{new[0]}T12:00", "end": f"{new[0]}T13:00", "rrule": f"FREQ=MONTHLY;{new[1]}"}
        return apply(who, [{"id": "2", "coll": "events", "key": "wall.1", "set": put}], **kind)

    monkeypatch.setattr(house.store, "apply", made)
    op = {"id": "2", "coll": "events", "key": "wall.1", "occurrence": on}
    op["set"] = {"start": f"{to}T12:00", "end": f"{to}T13:00"}
    if fine:
        house.said_here("wall", op)
    else:
        with pytest.raises(stress.Broken, match="not done"):
            house.said_here("wall", op)


def test_one_of_two_with_a_mark_is_split(house: stress.House) -> None:
    """The colour of the other one is not that of the later dates."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=8", **DINNER})
    house.settle()
    p, e = there(house, "google")
    say(house, "2", "wall.3", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    (other,) = [x for x in p.all() if x != e.id]
    p.told([other], lambda: p.g.person.edit(other, colorId="3"))
    house.settle()
    say(house, "3", "wall.1", split="2027-05-18", to="wall.2", set={"title": "#2 Cup"})
    assert not p.passed
    house.settle()
    assert not [words for _, words in verdict(house) if "made for" in words]


@pytest.mark.parametrize("held", ["a service", "here", "nobody"])
def test_cancelled_again_when_the_series_goes_on(house: stress.House, held: str) -> None:
    """All in one round: a date is cancelled, the series is cut short before it, and goes on."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    key = "wall.1@2027-06-01"
    house.said_here("wall", {"id": "2", "coll": "overrides", "key": key, "set": {"cancelled": True}})
    house.settle()
    if held == "here":
        say(house, "3", "wall.1", set={"rrule": WEEKS.format("520")})
    else:
        say(house, "3", "wall.1", split="2027-05-25", delete=True)
    if held != "a service":
        house.settle()
        assert not {d for x, ds in house.holds("#1").items() if x not in ("google", "hub") for d in ds}
    if held == "nobody":  # and Google does not have it any more
        events = house.google.calendars["primary"].events
        for i in [i for i, x in events.items() if x.get("recurringEventId")]:
            del events[i]
        assert not any(house.holds("#1").values())
    say(house, "4", "wall.1", set={"rrule": WEEKS.format("630")})
    by_nobody(house, "overrides", key, set={"cancelled": True})
    house.settle()
    found = verdict(house)
    if held == "nobody":
        assert [k for k, _ in found] == ["edit lost"] and "2027-06-01 gone" in found[0][1]
    else:
        assert not found
    asked = [k for k, n in house.oracle.unjudged.items() if n and "cancelled again" in k]
    assert bool(asked) == (held == "a service") and all("google" in k for k in asked)


def test_some_households_have_one_service_and_many_races() -> None:
    plain = stress.Options()
    kinds = [stress.alone(seed, plain) for seed in range(40)]
    assert [k.services for k in kinds if k is not plain] == [("outlook",), ("google",), ("outlook",), ("apple",)] * 2
    assert all(k.fixed == {"amid": "0.6", "if_match": "1"} for k in kinds if k is not plain)
    assert stress.alone(3, stress.Options({"if_match": "0"})).fixed["if_match"] == "0"
    for other in (stress.Options({"solo": "0"}), stress.Options({"amid": "0"}), stress.Options(services=("google",))):
        assert stress.alone(3, other) is other


def test_what_is_asleep_goes_along_with_a_split_and_wakes_there(house: stress.House) -> None:
    cut_short(house, title="#1 Party")
    first = DINNER["start"][:10]
    say(house, "4", "wall.1", split=first, to="wall.2", set={"title": "#2 Ours"})
    house.settle()
    house.check()
    say(house, "5", "wall.2", set={"rrule": WEEKS.format("630")})
    oracle, e = house.oracle, stress.read_hub(house.store, "wall.2")
    assert e.dates["2027-06-01"]["title"] == "#1 Party"  # it came along, and is there again
    oracle.said.clear()
    oracle.made["#2"] = (0, stress.replace(e, dates={}))
    assert not list(oracle._of_either("#2", e))
    for day, title in (("2027-06-01", "#1 Nobody's"), ("2027-06-08", "#1 Party")):  # no other text, and no other date
        dates = {day: {**e.dates["2027-06-01"], "title": title}}
        assert [w[0] for w in oracle._of_either("#2", stress.replace(e, dates=dates))] == ["nobody's value"]


# -- the rulings of work12: each accepted only as it was found to be right, and still a fault when it is not -----------


def dates(h: stress.House, i: str, day: str, key: str = "wall.1", who: str = "wall", **op: Any) -> None:
    answer = h.said_here(who, {"id": i, "coll": "overrides", "key": f"{key}@{day}", **op})
    assert "error" not in answer, answer


@pytest.mark.parametrize("fault", [False, True])
@pytest.mark.parametrize("said", ["cancelled", "as the series"])
def test_said_of_a_date_that_is_asleep(house: stress.House, said: str, fault: bool) -> None:
    """The phone still showed the date. What it said is to be there when the series has the date again."""
    day = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    dates(house, "2", day, set={"title": "#1 Own"})
    house.settle()
    house.check()
    base = house.store.rev
    say(house, "3", "wall.1", set={"rrule": WEEKS.format("520")})
    house.settle()
    house.check()
    op: dict[str, Any] = {"set": {"cancelled": True}} if said == "cancelled" else {"delete": True}
    other: dict[str, Any] = {"delete": True} if said == "cancelled" else {"set": {"cancelled": True}}
    dates(house, "4", day, who="phone", base=base, **op)
    house.settle()
    assert not verdict(house)
    if fault:
        by_nobody(house, "overrides", f"wall.1@{day}", **other)
    say(house, "5", "wall.1", set={"rrule": WEEKS.format("630")})
    house.settle()
    assert bool(verdict(house)) == fault


@pytest.mark.parametrize("fault", [False, True])
def test_a_date_that_is_set_to_what_it_has(house: stress.House, fault: bool) -> None:
    """Nothing is to be seen of it until its series changes, and then it stays."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    if not fault:
        dates(house, "2", "2027-06-08", set={"start": "2027-06-08T17:00", "end": "2027-06-08T18:00"})
    p, e = there(house, "google")
    p.told([e.id], lambda: p.change(e, {"start": e.start, "end": "2027-05-04T19:30", "tz": e.tz, "rule": e.rule}))
    house.settle()
    if fault:
        by_nobody(house, "overrides", "wall.1@2027-06-08", set={"start": "2027-06-08T17:00", "end": "2027-06-08T18:00"})
        house.settle()
    assert bool(verdict(house)) == fault


@pytest.mark.parametrize("own", [False, True])
def test_cancelled_in_the_event_it_was_split_from(house: stress.House, own: bool) -> None:
    """Outlook cannot have the series as it is now, and shows it as it was. A date that a split has given to another is
    cancelled there. That goes to the other one; not if that has something of its own that Outlook does not show."""
    day, rule = "2027-05-21", "FREQ=YEARLY;BYMONTH=5;BYDAY=3FR;COUNT=2"
    at = {"start": f"{day}T17:00", "end": f"{day}T18:00", "tz": "Europe/Oslo", "all_day": False}
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": rule, **at})
    house.settle()
    house.check()
    say(house, "2", "wall.1", set={"start": "2027-01-07T17:00", "end": "2027-01-07T18:00", "rrule": rule})
    house.settle()
    house.check()
    assert house.oracle.behind == {"#1": {"outlook"}}
    say(house, "3", "wall.1", split=day, to="wall.2", set={"title": "#2 Cup"})
    house.settle()
    house.check()
    if own:
        dates(house, "4", day, key="wall.2", set={"title": "#2 Own"})
        house.settle()
        house.check()
    p = house.people["outlook"]
    (e,) = [e for e in p.all().values() if e.mark == "#1"]
    p.told([e.id], lambda: p.cancel(e, day))
    house.settle()
    left = stress.read_hub(house.store, "wall.2").dates[day]
    assert (left and left["title"]) == ("#2 Own" if own else None)  # docs/family.md: not over what it had not seen
    if own:
        assert verdict(house) == []
        by_nobody(house, "overrides", f"wall.2@{day}", set={"cancelled": True})
        house.settle()
        house.oracle.said, house.oracle.behind = house.last_said, {"#1": {"outlook"}}
        assert {k for k, _ in verdict(house)} == {"changed by nobody"}


@pytest.mark.parametrize("again", [False, True])
def test_a_text_in_the_event_it_was_split_from(house: stress.House, again: bool) -> None:
    """Google was not read since the split, and somebody names one of the later dates there: that is for the new event.
    Not so when the old one has got such a date again."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "google")
    say(house, "2", "wall.1", split="2027-06-01", to="wall.2", set={"title": "#2 Cup"})
    house.settle()
    house.check()
    if again:
        say(house, "3", "wall.1", set={"rrule": WEEKS.format("630")})
        house.settle()
        house.check()
        (e,) = [e for e in p.all().values() if e.mark == "#1"]
        p.told([e.id], lambda: p.change_date(e, "2027-06-08", stress.on_that(e, "2027-06-08") | {"title": "#1 Own"}))
    else:  # as an app does that has not heard of it
        house.oracle.said["#1"] = {
            "2027-06-08 title": [stress.Said(9, "google", "2027-06-08 title", None, "#1 Own", was=e, now=e)]
        }
    by_nobody(house, "overrides", "wall.2@2027-06-08", set={"title": "#1 Own"})
    house.settle()
    assert ("changed by nobody" in {k for k, _ in verdict(house)}) == again


def test_a_date_that_only_kept_what_it_showed_is_not_edited(house: stress.House) -> None:
    """Cancelled on the wall. In Google, that had not heard of it, the whole series gets other texts, and the date keeps
    the old ones as its own. Nobody spoke of the date there: the cancel stays."""
    fixed = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    dates(house, "2", fixed, set={"start": "2027-06-09T07:15", "end": "2027-06-09T07:45"})
    house.settle()
    house.check()
    say(house, "3", "wall.1", set={"title": "#1 Dinner"})
    dates(house, "4", fixed, set={"cancelled": True})
    _, e = there(house, "google")
    before = copy.deepcopy(e)
    after = replace(copy.deepcopy(e), title="#1 Cup", notes="New")
    after.dates[fixed] |= {"title": "#1 Dinner", "notes": ""}
    house.oracle.note("google", {e.id: before}, {e.id: after})
    gone = house.oracle.said["#1"][f"{fixed} gone"]
    assert house.oracle._edited_after("#1", fixed, gone) is None
    after.dates[fixed] |= {"title": "#1 Own"}
    house.oracle.note("google", {e.id: before}, {e.id: after})
    assert house.oracle._edited_after("#1", fixed, gone)


@pytest.mark.parametrize("what", ["cancelled", "back", "edited"])
@pytest.mark.parametrize("own", [{"title": "#1 Own"}, {"start": "2027-06-08T19:00", "end": "2027-06-08T20:00"}])
@pytest.mark.parametrize("service", ["outlook", "apple"])
def test_a_cancel_and_another_text_of_the_series(house: stress.House, service: str, own: Any, what: str) -> None:
    """A date with something of its own is cancelled on the wall, and the whole series gets other texts in an app.
    Nobody there spoke of the date, so it is gone. When somebody did, it is there."""
    day = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "notes": "Cake", "rrule": WEEKS.format("630"), **DINNER})
    dates(house, "2", day, set=own)
    house.settle()
    house.check()
    dates(house, "3", day, set={"cancelled": True})
    p, e = there(house, service)
    if what == "edited":
        p.told([e.id], lambda: p.change_date(e, day, e.dates[day] | {"title": "#1 New"}))
        (e,) = p.all().values()
    p.told([e.id], lambda: p.change(e, {"title": "#1 Cup", "notes": "Tea"}))
    house.settle()
    if what == "back":  # what the program did in Google at 2172419
        by_nobody(house, "overrides", f"wall.1@{day}", delete=True)
        by_nobody(house, "overrides", f"wall.1@{day}", set={**own, "notes": "Cake"})
        house.settle()
    assert (stress.read_hub(house.store, "wall.1").dates.get(day, 0) is None) == (what == "cancelled")
    assert bool(verdict(house)) == (what == "back")


@pytest.mark.parametrize("fault", [False, True])
def test_split_after_it_was_put_back(house: stress.House, fault: bool) -> None:
    """Deleted here, put back in Apple, and split from its first date by a wall that knew of neither: all of it goes on
    as the new one."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    base = house.store.rev
    say(house, "2", "wall.1", delete=True)
    house.settle()
    p = house.people["apple"]
    i, was = p.trash.pop()
    p.told([i], lambda: p.restore(i, was))
    assert "#1" in house.oracle.put_back
    if not fault:
        say(house, "3", "wall.1", base=base, split="2027-05-04", to="wall.2", set={"title": "#2 Cup"})
    house.settle()
    if fault:
        by_nobody(house, "events", "wall.1", delete=True)
        house.settle()
    assert ("lost" in {k for k, _ in verdict(house)}) == fault


@pytest.mark.parametrize("saved", [False, True])
def test_the_older_text_saved_once_more(house: stress.House, saved: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "outlook")
    p.told([e.id], lambda: p.change(e, {"title": "#1 Old"}))
    house.now += 3600
    say(house, "2", "wall.1", set={"title": "#1 New"})
    house.now += 3600
    if saved:
        p.told([e.id], lambda: p.change(e, {"title": "#1 Old"}))
    house.settle()
    assert stress.read_hub(house.store, "wall.1").title == ("#1 Old" if saved else "#1 New")
    if not saved:
        assert not verdict(house)
        return
    assert not verdict(house)
    assert any("saved once more" in k for k in house.oracle.unjudged)


def test_the_older_text_wins_and_nobody_saved_it(house: stress.House) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "outlook")
    p.told([e.id], lambda: p.change(e, {"title": "#1 Old"}))
    house.now += 3600
    say(house, "2", "wall.1", set={"title": "#1 New"})
    house.settle()
    by_nobody(house, "events", "wall.1", set={"title": "#1 Old"})
    house.settle()
    assert "an older one won" in {k for k, _ in verdict(house)}


@pytest.mark.parametrize("fault", [False, True])
def test_the_newest_colour_after_a_person_put_it_back(house: stress.House, fault: bool) -> None:
    """We deleted it with one colour, a person put it back with another and deleted it, and it is made again."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    p, e = there(house, "google")
    p.told([e.id], lambda: p.g.person.edit(e.id, colorId="3"))
    house.settle()
    house.check()
    say(house, "2", "wall.1", delete=True)
    house.settle()
    assert p.bared
    if fault:  # it is made again without the one that it had
        say(house, "3", "wall.1", set={"title": "#1 Dinner"})
        house.settle()
        strip(p, next(iter(p.all())), {**p.more(next(iter(p.all())))}, {**p.more(next(iter(p.all()))), "colorId": None})
        assert "taken away" in {k for k, _ in verdict(house)}
        return
    i, was = p.trash.pop()
    p.told([i], lambda: p.restore(i, was))
    p.told([i], lambda: p.g.person.edit(i, colorId="7"))
    assert not p.bared
    house.settle()
    assert not verdict(house) and p.more(i)["colorId"] == "7"


def test_a_date_stays_asleep_while_its_event_is_a_single_one(house: stress.House) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    dates(house, "2", "2027-06-08", set={"title": "#1 Own"})
    house.settle()
    house.check()
    say(house, "3", "wall.1", set={"rrule": WEEKS.format("520")})
    house.settle()
    house.check()
    assert ("#1", "2027-06-08") in house.oracle.asleep
    say(house, "4", "wall.1", set={"rrule": "", "start": "2027-06-08T17:00", "end": "2027-06-08T18:00"})
    house.settle()
    assert not verdict(house)


@pytest.mark.parametrize("fault", [False, True])
def test_put_back_by_one_who_had_not_heard_of_a_cancel(house: stress.House, fault: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "outlook")
    was = copy.deepcopy(p.keep(e))
    say(house, "2", "wall.1", set={"rrule": WEEKS.format("520")})
    if not fault:
        g, f = there(house, "google")  # who still has the date
        g.told([f.id], lambda: g.cancel(f, "2027-06-08"))
        house.step("google")
    say(house, "3", "wall.1", delete=True)
    house.settle()
    house.check()
    p.told([e.id], lambda: p.restore(e.id, was))
    house.settle()
    if fault:
        by_nobody(house, "overrides", "wall.1@2027-06-08", set={"cancelled": True})
        house.settle()
    assert stress.read_hub(house.store, "wall.1").dates == {"2027-06-08": None}
    assert bool(verdict(house)) == fault


@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("read", [False, True])
def test_a_date_in_outlook_in_the_instant_of_our_rule(tmp_path: Path, read: bool, cancel: bool) -> None:
    """Outlook drops what a date has when its series gets another rule, and gives the series no new version when a date
    changes. Not an excuse for what the program had read before it wrote."""
    fixed = {**KIND, "if_match": "1", "master_follows": "0", "drops_dates": "1", "amid": "0"}
    h = stress.House(tmp_path, 1, stress.Options(fixed, services=("outlook",)))
    h.trouble, h.quiet = 0.0, True
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=8", **DINNER})
    h.settle()
    h.check()
    p, e = there(h, "outlook")
    way, done = h.ways["outlook"], []
    give = way.give
    day = "2027-05-18"

    def amid(q: httpx.Request) -> httpx.Response:
        if q.method == "PATCH" and b"recurrence" in q.content and not done:
            done.append(1)
            title = stress.on_that(e, day) | {"title": "#1 Match"}
            p.told([e.id], lambda: p.cancel(e, day) if cancel else p.change_date(e, day, title))
            way.race(q, h.oracle.n - 1)
            if read:
                way.seen[e.id] = h.oracle.n
        return give(q)

    way.give = amid  # type: ignore[method-assign]
    say(h, "2", "wall.1", set={"rrule": "FREQ=WEEKLY;COUNT=6"})
    h.settle()
    assert done and h.oracle.races == {"#1": {f"{day} {'gone' if cancel else 'title'}"}} and len(h.raced) == 1
    assert bool(verdict(h)) == read
    assert h.oracle.limits == ({} if read else {stress.INSTANT_OUTLOOK: 1})


@pytest.mark.parametrize("after", [60, 2000])
def test_deleted_by_a_person_while_our_delete_may_still_come(house: stress.House, after: int) -> None:
    """Deleted here; we are stopped as we ask Apple for it, and are then refused. Put back in Outlook, so it is wanted.
    When a person deletes it in Apple just then, it may have been us, and it is made again: for 15 minutes."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    house.check()
    say(house, "2", "wall.1", delete=True)
    house.step("outlook")
    apple, p = house.ways["apple"], house.people["apple"]
    (i,) = p.all()
    for what in ("crash", "429"):
        apple.plan = lambda q, what=what: what if q.method == "DELETE" else ""
        house.safely(house.step, "apple")
        house.now += 5
    apple.plan = None
    assert not apple.asked[i].heard and not apple.asked[i].answered
    o = house.people["outlook"]
    j, was = o.trash.pop()
    o.told([j], lambda: o.restore(j, was))
    house.step("outlook")
    house.step("apple")
    assert "wall.1" in house.store.all("events") and i in p.all()
    house.step("google")
    house.check()
    house.now += after
    p.told([i], lambda: p.remove(p.one(i)))
    house.step("apple")
    house.settle()
    left = [x for q in house.people.values() for x in q.all()]
    assert len(left) == (3 if after < 900 else 0)
    house.check()  # and it is deleted once more there, for good
    assert [why for _, why, _ in house.reappeared] == (
        ["apple: a delete that had no answer 15 minutes before a person deleted it there too"] if after < 900 else []
    )


@pytest.mark.parametrize("fault", [False, True])
def test_brought_back_by_the_one_who_deleted_it(house: stress.House, fault: bool) -> None:
    """The phone deletes it, and then changes one date of it: it is there again, without what its other dates had. Not
    so when the wall does that, which had not heard of it."""
    day = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    dates(house, "2", day, set={"cancelled": True})
    house.settle()
    house.check()
    base = house.store.rev

    def shorter() -> None:
        p, e = there(house, "google")
        p.told([e.id], lambda: p.change(e, {"start": e.start, "end": e.end, "tz": e.tz, "rule": WEEKS.format("520")}))

    if not fault:
        shorter()
    phone = {"id": "3", "coll": "events", "key": "wall.1", "base": base, "delete": True}
    assert "error" not in house.said_here("phone", phone)
    dates(house, "4", "2027-05-11", who="wall" if fault else "phone", base=base, set={"title": "#1 Own"})
    assert (day in stress.read_hub(house.store, "wall.1").dates) == fault
    house.settle()
    if fault:
        house.check()
        shorter()
        house.settle()
    assert not verdict(house) and "20270520" in stress.read_hub(house.store, "wall.1").rule
    assert (("#1", day) in house.oracle.asleep) == fault
    if fault:
        by_nobody(house, "overrides", f"wall.1@{day}", delete=True)
    say(house, "6", "wall.1", set={"rrule": WEEKS.format("630")})
    house.settle()
    assert bool(verdict(house)) == fault


@pytest.mark.parametrize("edited", [False, True])
def test_a_cancelled_date_that_was_seen_there_for_a_moment(house: stress.House, edited: bool) -> None:
    """Google shows the cancelled dates of a series that we move until we cancel them again. Who edits one just then
    wants it. Nobody did: it has to be cancelled."""
    day = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    dates(house, "2", day, set={"cancelled": True})
    house.settle()
    house.check()
    _, e = there(house, "google")
    before = replace(copy.deepcopy(e), dates={})
    own = {day: stress.on_that(e, day) | {"title": "#1 Own"}}
    if edited:
        house.oracle.note("google", {e.id: before}, {e.id: replace(copy.deepcopy(before), dates=own)})
    by_nobody(house, "overrides", f"wall.1@{day}", delete=True)
    by_nobody(house, "overrides", f"wall.1@{day}", set={"title": "#1 Own"})
    house.settle()
    assert bool(verdict(house)) != edited


@pytest.mark.parametrize("fault", [False, True])
def test_back_with_the_time_that_a_date_had(house: stress.House, fault: bool) -> None:
    """A date with its own time is cut off, the event deleted, and an old copy put back in Outlook. It comes with the
    time that the date had here (docs/family.md); not with one that nobody ever gave it."""
    day = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    p, e = there(house, "outlook")
    was = copy.deepcopy(p.keep(e))
    dates(house, "2", day, set={"start": f"{day}T20:00", "end": f"{day}T21:00"})
    house.settle()
    house.check()
    say(house, "3", "wall.1", delete=True)
    house.settle()
    house.check()
    p.told([e.id], lambda: p.restore(e.id, was))
    house.settle()
    house.oracle.said.pop("#1", None)
    house.oracle.made["#1"] = house.oracle.n - 1, replace(stress.read_hub(house.store, "wall.1"), dates={})
    if fault:
        by_nobody(house, "overrides", f"wall.1@{day}", set={"start": f"{day}T22:00", "end": f"{day}T23:00"})
        house.settle()
    wrong = [w for w in house.oracle._unsaid("#1", stress.read_hub(house.store, "wall.1"))]
    assert bool(wrong) == fault


def test_moved_while_it_had_no_rule_in_between() -> None:
    """The wall gave it another rule, which takes two writes in Outlook. A person moves it between them, to a Thursday:
    their time and that rule, moved along."""
    oracle = stress.Oracle()
    base = {"title": "#1", "location": "", "notes": "", "tz": "Asia/Tokyo", "dates": {}, "strays": []}

    def ev(start: str, rule: str) -> stress.Ev:
        return stress.Ev(id="x", start=f"{start}T01:00", end=f"{start}T02:00", rule=rule, **base)

    a, b = ev("2028-02-29", "FREQ=WEEKLY;BYDAY=TU,SA,SU"), ev("2028-03-01", "FREQ=WEEKLY;BYDAY=MO,WE,SU")
    one, moved = replace(b, rule=""), ev("2027-10-14", "")
    edits = [
        stress.Said(1, "hub", "time", 0, 0, was=a, now=b),
        stress.Said(2, "outlook", "time", 0, 0, was=one, now=moved),
    ]
    good = [replace(moved, rule=f"FREQ=WEEKLY;BYDAY={d}").said()["time"] for d in ("MO,TU,TH", "MO,WE,SU", "TU,SA,SU")]
    got = oracle._half_written("#1", edits)
    assert good[0] in got and good[2] not in got and moved.said()["time"] not in got


def test_a_day_that_became_another_date() -> None:
    """Wednesdays and Thursdays become Fridays here, before Outlook knows. Somebody names a Thursday there. Then the
    series is moved a day back here: what is on that Thursday now is what was on the Friday."""
    base = {"title": "#1", "location": "", "notes": "", "tz": "Europe/Oslo", "strays": []}

    def ev(day: str, on: str, dates: Any = None) -> stress.Ev:
        rule = f"FREQ=WEEKLY;BYDAY={on}"
        return stress.Ev(id="x", start=f"{day}T09:00", end=f"{day}T10:00", rule=rule, dates=dates or {}, **base)

    old, fri, thu = ev("2027-06-02", "WE,TH"), ev("2027-06-04", "FR"), ev("2027-06-03", "TH")
    named = replace(old, dates={"2027-06-10": {"title": "#1 Own"}})
    ours = [
        stress.Said(1, "hub", "time", 0, 0, was=old, now=fri),
        stress.Said(3, "hub", "time", 0, 0, was=fri, now=thu),
    ]
    edit = stress.Said(2, "outlook", "2027-06-10 title", None, "#1 Own", was=old, now=named)
    other = stress.Oracle._other_day
    assert other({"time": ours}, "2027-06-10", [edit])
    assert not other({"time": ours[:1]}, "2027-06-10", [edit])  # it was not moved
    assert not other({"time": ours[1:]}, "2027-06-10", [edit])  # it had that day until then
    assert not other({"time": ours}, "2027-06-10", [replace(edit, n=4)])  # named when it was that date


def at_our_write(h: stress.House, service: str, key: bytes, act: Any, read: bool) -> list[int]:
    """`act` when our first write with `key` is on its way to the series. `read`: we had read the event after that."""
    way, done = h.ways[service], []
    p, e = there(h, service)
    give = way.give

    def amid(q: httpx.Request) -> httpx.Response:
        if q.method == "PATCH" and key in q.content and q.url.path.endswith(e.id) and not done:
            done.append(1)
            p.told([e.id], lambda: act(p, e))
            if read:
                way.seen[e.id] = h.oracle.n
        return give(q)

    way.give = amid  # type: ignore[method-assign]
    return done


@pytest.mark.parametrize("apart", ["0", "2"])
def test_edits_apart_from_our_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, apart: str) -> None:
    """`--set apart=2`: no edit while the sync is at work, and none within two seconds of a write."""
    h = stress.House(tmp_path, 7, stress.Options({**KIND, "amid": "0.6", "apart": apart}))
    writes, edits, during = [], [], []
    edit, act, give = h.edit, stress.There.act, stress.Trouble.give

    def noted(*args: Any, do: Any) -> Any:
        edits.append(h.now)
        during.extend(h.active)
        return do(*args)

    def sent(way: Any, q: httpx.Request) -> httpx.Response:
        if q.method in ("PUT", "PATCH", "DELETE"):
            writes.append(h.now)
        return give(way, q)

    monkeypatch.setattr(h, "edit", lambda: [noted(do=edit), edits.append(h.now)])
    monkeypatch.setattr(stress.There, "act", lambda *a: noted(*a, do=act))
    monkeypatch.setattr(stress.Trouble, "give", sent)
    h.round(60)
    near = [e for e in edits if any(abs(e - w) < 2 for w in writes)]
    assert bool(writes) and bool(near) == bool(during) == (apart == "0")


@pytest.mark.parametrize("said", ["title", "time", "cancel", "back"])
@pytest.mark.parametrize("near", ["", "read before", "other part", "other date", "other rewrites"])
def test_a_date_in_google_in_the_instant_of_our_move(tmp_path: Path, said: str, near: str) -> None:
    """The accepted limit L2, and what is next to it: an edit that we had read before we moved the series, another part
    of that date, another date, and a Google that keeps what dates have when their series is moved."""
    fixed = {**KIND, "rewrites": "kept" if near == "other rewrites" else "reported", "amid": "0", "stamps": "later"}
    h = stress.House(tmp_path, 1, stress.Options(fixed, services=("google",)))
    h.trouble, h.quiet = 0.0, True
    day, other = "2027-05-18", "2027-05-25"
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=8", **DINNER})
    dates(h, "2", day, set={"cancelled": True} if said == "back" else {"location": "Hall"})
    if said != "back" or near == "other date":
        dates(h, "3", other, set={"title": "#1 Other"})
    h.settle()
    h.check()

    def act(p: Any, e: Any) -> None:
        if said == "cancel":
            p.cancel(e, day)
            return
        if said == "back":
            p.uncancel(e, day)
            return
        own = {"start": f"{day}T21:00", "end": f"{day}T22:00"} if said == "time" else {"title": "#1 Match"}
        p.change_date(e, day, (e.dates.get(day) or stress.on_that(e, day)) | own)

    done = at_our_write(h, "google", b"dateTime", act, near == "read before")
    say(h, "4", "wall.1", set={"start": "2027-05-04T19:00", "end": "2027-05-04T20:00"})
    h.settle()
    assert done
    if near == "other rewrites":  # nothing is lost by itself there: a fault of ours
        by_nobody(h, "overrides", f"wall.1@{day}", delete=True)
        if said == "back":
            by_nobody(h, "overrides", f"wall.1@{day}", set={"cancelled": True})
    if near == "other date":
        by_nobody(h, "overrides", f"wall.1@{other}", delete=True)
    if near == "other part":
        if said in ("back", "cancel"):
            by_nobody(h, "overrides", f"wall.1@{day}", delete=True)
            by_nobody(h, "overrides", f"wall.1@{day}", set={"notes": "nobody said so"})
        else:
            by_nobody(h, "overrides", f"wall.1@{day}", delete=True)
    h.settle()
    wrong = verdict(h)
    assert bool(wrong) == bool(near), wrong
    assert h.oracle.limits == ({} if near else {stress.INSTANT_MOVE: 1})


@pytest.mark.parametrize("near", ["", "read before", "other part", "it looks"])
def test_a_series_in_outlook_without_if_match_in_the_instant_of_our_write(tmp_path: Path, near: str) -> None:
    """An Outlook that does not look at If-Match takes our new start for a series that somebody has just given another
    start and rule: their rule and our start, on a day that nobody named. Accepted only there, only for the time, and
    only in that instant."""
    fixed = {**KIND, "if_match": "1" if near == "it looks" else "0", "amid": "0"}
    h = stress.House(tmp_path, 1, stress.Options(fixed, services=("outlook",)))
    h.trouble, h.quiet = 0.0, True
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "location": "Hall", "rrule": "FREQ=WEEKLY;COUNT=8", **DINNER})
    h.settle()
    h.check()

    def act(p: Any, e: Any) -> None:
        when = p.body({"start": "2027-06-27T09:00", "end": "2027-06-27T10:00"}, e.tz)
        last = {"type": "relativeMonthly", "interval": 1, "daysOfWeek": ["sunday"], "index": "last"}
        until = {"type": "endDate", "startDate": "2027-06-27", "endDate": "2027-11-30"}
        p.o.person_edits(e.id, **when, recurrence={"pattern": last, "range": until})

    done = at_our_write(h, "outlook", b"dateTime", act, near == "read before")
    say(h, "2", "wall.1", set={"start": "2027-05-04T19:00", "end": "2027-05-04T21:30"})
    h.settle()
    assert done
    if near == "other part":
        by_nobody(h, "events", "wall.1", set={"location": ""})
        h.settle()
    wrong = verdict(h)
    assert bool(wrong) == (near in ("read before", "other part"))
    assert h.oracle.limits == ({stress.INSTANT_BLIND: 1} if not near else {})


@pytest.mark.parametrize("moved", [False, True])
def test_put_back_and_cancelled_again(moved: bool) -> None:
    """Who puts a cancelled date back wants it, also when two do. Who moves the series does not say so: the service then
    brings back all its dates by itself."""
    weeks, day = "FREQ=WEEKLY;COUNT=5", "2027-05-25"
    old = ev(rule=weeks, dates={day: None})
    there_, late = ev(rule=weeks), {"start": "2027-05-04T19:00", "end": "2027-05-04T20:00"} if moved else {}
    o = stress.Oracle()
    o.agreed = {"#1": old}
    for side in ("google", "apple"):
        o.note(side, {"1": old}, {"1": replace(there_, **late)})
    assert not list(o._parts("#1", replace(there_, **late)))
    again = [kind for kind, *_ in o._parts("#1", replace(old, **late))]
    assert again == ([] if moved else ["cancelled again"])


# -- the rulings of work14 --------------------------------------------------------------------------------------------


def weekly(h: stress.House, day: str = "", **own: Any) -> None:
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    if own:
        dates(h, "2", day, set=own)
    h.settle()
    h.check()
    h.now += 2000


@pytest.mark.parametrize("own", [False, True])
def test_google_writes_the_new_text_on_a_date_that_was_cancelled(house: stress.House, own: bool) -> None:
    """Cancelled in Outlook. In Google somebody renames the whole series, and Google writes that over the date's own
    name. Nobody spoke of the date there. It is another thing when somebody did, and the date is cancelled all the
    same."""
    day = "2027-06-08"
    weekly(house, day, title="#1 Own")
    p, e = there(house, "outlook")
    p.told([e.id], lambda: p.cancel(e, day))
    g, s = there(house, "google")
    if own:
        g.told([s.id], lambda: g.change_date(s, day, s.dates[day] | {"title": "#1 Match"}))
    else:
        g.told([s.id], lambda: g.change(s, {"title": "#1 Supper"}))
    house.settle()
    if own:
        by_nobody(house, "overrides", f"wall.1@{day}", set={"cancelled": True})
        house.settle()
    assert [k for k, _ in verdict(house)] == ["cancelled over an edit"] * own


@pytest.mark.parametrize("fault", [False, True])
def test_google_writes_over_the_own_text_of_a_date(house: stress.House, fault: bool) -> None:
    """The same with a date that is there: it may have its own text, or the new one, and none that nobody gave it."""
    day = "2027-06-08"
    weekly(house, day, notes="Bring the ball")
    g, s = there(house, "google")
    g.told([s.id], lambda: g.change(s, {"notes": "Supper"}))
    house.settle()
    by_nobody(house, "overrides", f"wall.1@{day}", set={"notes": "nobody said so" if fault else "Bring the ball"})
    house.settle()
    assert [k for k, _ in verdict(house)] == ["edit lost"] * fault


@pytest.mark.parametrize("spoken", [False, True])
def test_the_last_word_on_a_date_is_not_what_it_only_kept(house: stress.House, spoken: bool) -> None:
    """The wall names a date. Later somebody in Outlook, that has not heard of it, gives the series another name, and
    the date keeps the old one there: that is no word on the date. It is when they gave it the date."""
    day = "2027-06-08"
    weekly(house, day, location="Hall")
    dates(house, "3", day, set={"title": "#1 Match"})
    house.now += 2000
    p, e = there(house, "outlook")
    if spoken:
        p.told([e.id], lambda: p.change_date(e, day, e.dates[day] | {"title": "#1 Later"}))
    else:
        house.oracle.note("outlook", {e.id: e}, {e.id: replace(copy.deepcopy(e), title="#1 Supper")})
        assert ("#1", f"{day} title") in house.oracle.echoes
    hub = stress.read_hub(house.store, "wall.1")
    edits = house.oracle.said["#1"][f"{day} title"]
    assert [k for k, *_ in house.oracle._nobodys("#1", hub, f"{day} title", edits)] == ["an older one won"] * spoken


@pytest.mark.parametrize("fault", [False, True])
def test_a_date_that_follows_its_series_again(house: stress.House, fault: bool) -> None:
    """In Outlook a date gets another time, and keeps the notes that it had copied while the series gets others. It may
    follow the series, and not have what nobody said."""
    day = "2027-06-08"
    weekly(house, day, start=f"{day}T19:00", end=f"{day}T20:00")
    _, e = there(house, "outlook")
    now = replace(copy.deepcopy(e), notes="Supper")
    house.oracle.note("outlook", {e.id: e}, {e.id: now})
    say(house, "3", "wall.1", set={"notes": "Supper"})
    if fault:
        dates(house, "4", day, set={"notes": "nobody said so"})
        house.oracle.said["#1"][f"{day} notes"].pop()
        house.oracle.echoes.add(("#1", f"{day} notes"))
    house.oracle.said["#1"]["notes"].pop()
    hub = stress.read_hub(house.store, "wall.1")
    assert bool([x for x in house.oracle._parts("#1", hub)]) == fault


@pytest.mark.parametrize("notes", ["Bring the ball", "Bring the bat", None])
def test_a_date_wakes_with_the_last_that_a_person_gave_it(house: stress.House, notes: str | None) -> None:
    """It was asleep, and its event deleted and put back in a calendar with the longer series. It has what it had last,
    and neither what it had before that, nor what was taken away again."""
    day = "2027-06-08"
    weekly(house, day, notes="Bring the bat")
    dates(house, "3", day, set={"notes": "Bring the ball"})
    if notes is None:
        dates(house, "4", day, delete=True)
    house.settle()
    house.check()
    say(house, "5", "wall.1", set={"rrule": WEEKS.format("530")})
    house.settle()
    house.check()
    say(house, "6", "wall.1", delete=True)
    house.settle()
    house.check()
    say(house, "7", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    by_nobody(house, "overrides", f"wall.1@{day}", set={"notes": notes or "Bring the ball"})
    house.settle()
    assert bool(verdict(house)) == (notes != "Bring the ball")


@pytest.mark.parametrize("fault", [False, True])
def test_said_under_the_key_that_an_event_had_before(house: stress.House, fault: bool) -> None:
    """A screen that has not heard of a split names one of the later dates under the old key: that is for the new event,
    and an edit of it."""
    weekly(house)
    say(house, "3", "wall.1", split="2027-06-01", to="wall.2", set={"title": "#2 Cup"})
    house.settle()
    house.check()
    dates(house, "4", "2027-06-08", set={"title": "#1 Match"})
    house.settle()
    assert stress.read_hub(house.store, "wall.2").dates["2027-06-08"]["title"] == "#1 Match"
    if fault:
        by_nobody(house, "overrides", "wall.2@2027-06-08", set={"title": "#1 No"})
        house.settle()
    assert bool(verdict(house)) == fault


@pytest.mark.parametrize("fault", [False, True])
def test_only_what_brings_an_event_back_is_said_by_it(house: stress.House, fault: bool) -> None:
    """A phone gives a deleted event a name, and so it is back. Its notes are not the phone's: those that somebody gave
    it in Outlook, where it was put back just before, stay, and are no older ones that won."""
    weekly(house, "2027-06-08", notes="Hall")
    say(house, "3", "wall.1", delete=True)
    house.settle()
    house.check()
    p = house.people["outlook"]
    i, was = p.trash.pop()
    p.told([i], lambda: p.restore(i, was))
    (e,) = p.all().values()
    p.told([i], lambda: p.change(e, {"notes": "Bring the ball"}))
    house.now += 2000
    say(house, "4", "wall.1", set={"title": "#1 Supper"})
    assert ("#1", "notes") in {x[1:] for x in house.oracle.brought}
    house.settle()
    if fault:
        by_nobody(house, "events", "wall.1", set={"notes": "nobody said so"})
        house.settle()
    assert bool(verdict(house)) == fault


@pytest.mark.parametrize("fault", [False, True])
def test_a_cancel_that_is_asleep_goes_along_with_its_series(house: stress.House, fault: bool) -> None:
    """A phone that still sees the longer series cancels a date that is asleep, and another moves the series by a day:
    the cancel is a day later now."""
    weekly(house)
    say(house, "3", "wall.1", set={"rrule": WEEKS.format("530")})
    house.settle()
    house.check()
    dates(house, "4", "2027-06-08", set={"cancelled": True})
    at = {"start": "2027-05-12T17:00", "end": "2027-05-12T18:00"}
    say(house, "5", "wall.1", occurrence="2027-05-11", set=at)
    house.settle()
    house.check()
    say(house, "6", "wall.1", set={"rrule": WEEKS.format("630")})
    if fault:
        by_nobody(house, "overrides", "wall.1@2027-06-09", delete=True)
    house.settle()
    if not fault:
        assert stress.read_hub(house.store, "wall.1").dates == {"2027-06-09": None}
    assert [k for k, _ in verdict(house)] == ["edit lost"] * fault


@pytest.mark.parametrize("until", ["20270917", "20280422", "20271001"])
def test_a_last_date_that_moves_with_a_single_event(until: str) -> None:
    """Outlook shows a series as one event for a moment, and a person moves that: the series moves, all of it, or keeps
    its last date. No other."""
    rule = "FREQ=DAILY;INTERVAL=5;UNTIL={}"
    old = stress.Ev("a", "#1 A", "", "", "2027-10-31", "2027-11-03", stress.HOME, rule.format("20280422"))
    one = replace(old, rule="")
    new = replace(one, start="2027-03-27T02:15", end="2027-03-27T03:45")
    oracle = stress.Oracle()
    oracle.agreed["#1"] = old
    said = [stress.Said(1, "outlook", "time", one.said()["time"], new.said()["time"], was=one, now=new)]
    first = replace(old, rule="FREQ=DAILY;INTERVAL=5")
    said.insert(0, stress.Said(0, "outlook", "time", first.said()["time"], old.said()["time"], was=first, now=old))
    oracle.agreed["#1"] = first
    got = replace(new, rule=rule.format(until)).said()["time"]
    assert (got in oracle._half_written("#1", said)) == (until != "20271001")


@pytest.mark.parametrize("end", ["12:00", "13:00", "11:00"])
def test_an_end_beside_a_start_that_the_clocks_skip(end: str) -> None:
    """Outlook shows 03:00 for a start at 02:00, and somebody there says that it ends at 12:00: from 03:00 to 12:00."""
    rule = "FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU"
    old = stress.Ev("a", "#1 A", "", "", "2027-03-28T02:00", "2027-03-28T02:15", stress.HOME, rule)
    here = replace(old, start="2027-03-28T03:00", end="2027-03-28T03:15")
    cut, late = replace(here, rule=f"{rule};UNTIL=20280325T225959Z"), replace(old, end="2027-03-28T12:00")
    said = [
        stress.Said(1, "hub", "time", here.said()["time"], cut.said()["time"], was=here, now=cut),
        stress.Said(2, "outlook", "time", old.said()["time"], late.said()["time"], was=old, now=late),
    ]
    got = replace(cut, end=f"2027-03-28T{end}").said()["time"]
    assert stress.Oracle._mixed(said, got) == (end != "11:00")


@pytest.mark.parametrize("read", ["", "ids", "all"])
def test_a_date_that_is_asleep_in_the_instant_of_our_rule(tmp_path: Path, read: str) -> None:
    """The limit L1 for a date that our shorter rule leaves out. An answer with nothing but ids is no reading."""
    fixed = {**KIND, "if_match": "1", "master_follows": "0", "drops_dates": "1", "amid": "0"}
    h = stress.House(tmp_path, 1, stress.Options(fixed, services=("outlook",)))
    h.trouble, h.quiet = 0.0, True
    day = "2027-06-08"
    weekly(h)
    way, done = h.ways["outlook"], []
    p, e = there(h, "outlook")
    give = way.give

    def amid(q: httpx.Request) -> httpx.Response:
        if q.method == "PATCH" and b"recurrence" in q.content and not done:
            done.append(1)
            p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | {"title": "#1 Match"}))
            if read:
                select = "id,changeKey" if read == "ids" else "id,subject"
                url = f"https://graph.microsoft.com/v1.0/me/calendar/events?$select={select}"
                way.dropped(
                    "", httpx.Request("GET", url, headers={k: q.headers[k] for k in ("Authorization", "Prefer")})
                )
        return give(q)

    way.give = amid  # type: ignore[method-assign]
    say(h, "3", "wall.1", set={"rrule": WEEKS.format("530")})
    h.settle()
    assert done
    wrong = verdict(h)
    assert bool(wrong) == (read == "all"), wrong
    assert h.oracle.limits == ({} if wrong else {stress.INSTANT_OUTLOOK: 1})


@pytest.mark.parametrize("rewrites", ["kept", "moved"])
@pytest.mark.parametrize("other", ["", "named", "cancelled"])
def test_cancelled_in_google_in_the_instant_of_our_move(tmp_path: Path, rewrites: str, other: str) -> None:
    """A Google that keeps what dates have. Another date, that nobody touched, shows that it does: then the cancel is a
    person's, and to lose it is a fault. Without one nobody can say whose it is, and the date stays. One that had been
    cancelled long before shows nothing either."""
    h = stress.House(
        tmp_path,
        1,
        stress.Options({**KIND, "rewrites": rewrites, "amid": "0", "stamps": "later"}, services=("google",)),
    )
    h.trouble, h.quiet = 0.0, True
    day = "2027-06-08"
    weekly(h, "2027-06-15", **{"": {}, "named": {"title": "#1 Other"}, "cancelled": {"cancelled": True}}[other])
    done = at_our_write(h, "google", b"dateTime", lambda p, e: p.cancel(e, day), False)
    say(h, "3", "wall.1", set={"start": "2027-05-04T19:00", "end": "2027-05-04T20:00"})
    h.settle()
    assert done
    by_nobody(h, "overrides", f"wall.1@{day}", delete=True)
    h.settle()
    wrong = verdict(h)
    assert [k for k, _ in wrong] == ["cancel lost"] * (other == "named")
    assert h.oracle.limits == ({} if other == "named" else {stress.INSTANT_CANCEL: 1})


@pytest.mark.parametrize("to", ["03:00", "00:30"])
@pytest.mark.parametrize("cancel", [False, True])
def test_a_date_whose_day_by_utc_is_another_after_our_move(tmp_path: Path, to: str, cancel: bool) -> None:
    """Google leaves nothing of what a person gave such a date just then, not even a cancelled one. Where the day by
    UTC stays, it has it, and to lose it is a fault."""
    h = stress.House(
        tmp_path, 1, stress.Options({**KIND, "rewrites": "moved", "amid": "0", "stamps": "later"}, services=("google",))
    )
    h.trouble, h.quiet = 0.0, True
    day, at = "2027-11-30", {"tz": "Europe/Oslo", "all_day": False}
    rule = "FREQ=WEEKLY;COUNT=10"
    first = {"start": "2027-11-02T00:15", "end": "2027-11-02T00:45"}
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": rule, **first, **at})
    dates(h, "1b", "2027-12-07", set={"title": "#1 Other"})  # shows that this Google takes them along
    h.settle()
    h.check()

    def act(p: Any, e: Any) -> None:
        if cancel:
            p.cancel(e, day)
            return
        p.change_date(e, day, stress.on_that(e, day) | {"start": f"{day}T18:00", "end": f"{day}T19:30"})

    done = at_our_write(h, "google", b"dateTime", act, False)
    say(h, "2", "wall.1", set={"start": f"2027-11-02T{to}", "end": "2027-11-02T04:00"})
    h.settle()
    assert done
    if to == "00:30":
        by_nobody(h, "overrides", f"wall.1@{day}", delete=True)
        h.settle()
    wrong = verdict(h)
    assert bool(wrong) == (to == "00:30"), wrong
    assert h.oracle.limits == ({} if wrong else {stress.INSTANT_CARRIED: 1})


@pytest.mark.parametrize("gave", ["time", "cancel"])
def test_a_date_that_is_itself_gone_is_no_limit(tmp_path: Path, gave: str) -> None:
    """Google leaves nothing of a date. Its own hours may be lost so, and a cancelled one may be back. But when the date
    itself ends cancelled, and it was not that which a person did, it is a fault, whoever came to it and how."""
    fixed = {**KIND, "rewrites": "moved", "amid": "0", "stamps": "later"}
    h = stress.House(tmp_path, 1, stress.Options(fixed, services=("google",)))
    h.trouble, h.quiet = 0.0, True
    day, at = "2027-11-30", {"tz": "Europe/Oslo", "all_day": False}
    first = {"start": "2027-11-02T00:15", "end": "2027-11-02T00:45", "rrule": "FREQ=WEEKLY;COUNT=10"}
    say(h, "1", "wall.1", set={"title": "#1 Dinner", **first, **at})
    dates(h, "1b", "2027-12-07", set={"title": "#1 Other"})
    h.settle()
    h.check()

    def act(p: Any, e: Any) -> None:
        if gave == "cancel":
            p.cancel(e, day)
        else:
            p.change_date(e, day, stress.on_that(e, day) | {"start": f"{day}T18:00", "end": f"{day}T19:30"})

    done = at_our_write(h, "google", b"dateTime", act, False)
    say(h, "2", "wall.1", set={"start": "2027-11-02T03:00", "end": "2027-11-02T04:00"})
    h.settle()
    assert done
    assert stress.INSTANT_CARRIED in {why for _, _, why in h.oracle.raced.values()}
    gone = day if gave == "time" else "2027-11-23"  # a neighbour of the one that a person did cancel
    by_nobody(h, "overrides", f"wall.1@{gone}", set={"cancelled": True})
    h.settle()
    assert "changed by nobody" in [k for k, _ in verdict(h)]


@pytest.mark.parametrize(
    "to, who",
    [
        ("2027-05-11T07:00", "nobody"),
        ("2027-05-12T01:15", "nobody"),
        ("2027-05-11T07:00", "a person"),
        ("2027-05-11T07:00", "its own before"),
    ],
)
def test_a_date_left_at_the_old_hours(tmp_path: Path, to: str, who: str) -> None:
    """We move a series just after a date got a name in Google. That it stays at the hours that the series had is right
    only if a person gave it those."""
    fixed = {**KIND, "rewrites": "moved", "amid": "0", "stamps": "later"}
    h = stress.House(tmp_path, 1, stress.Options(fixed, services=("google",)))
    h.trouble, h.quiet = 0.0, True
    weekly(h)
    first = stress.on_that(there(h, "google")[1], "2027-06-08")
    rows = {"start": first["start"], "end": first["end"]}
    done = at_our_write(
        h,
        "google",
        b"dateTime",
        lambda p, e: p.change_date(e, "2027-06-08", stress.on_that(e, "2027-06-08") | {"title": "#1 Match"}),
        False,
    )
    say(h, "3", "wall.1", occurrence="2027-05-11", set={"start": to, "end": to[:11] + "08:30"})
    h.settle()
    assert done
    day = "2027-06-08" if to.startswith("2027-05-11") else "2027-06-09"
    if who == "a person":
        dates(h, "4", day, set=rows)
    else:
        by_nobody(h, "overrides", f"wall.1@{day}", set=rows)
    if who == "its own before":  # as when it had been an exception all along
        h.oracle.given.setdefault("#1", {}).setdefault(day, {})["time"] = 0, (rows["start"], rows["end"], stress.HOME)
    h.settle()
    assert [k for k, _ in verdict(h)] == (["changed by nobody"] if who == "nobody" else [])


@pytest.mark.parametrize("fault", [False, True])
def test_the_date_that_only_google_has_before_the_first(house: stress.House, fault: bool) -> None:
    """A series that begins at a time the clocks skip is in Google as one that begins a week earlier, without that date.
    Somebody lets it go on there, and has said nothing of that date."""
    first = {"start": "2027-03-28T02:00", "end": "2027-03-28T02:30", "tz": "Europe/Oslo", "all_day": False}
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;UNTIL=20270430T215959Z", **first})
    house.settle()
    house.check()
    house.now += 2000
    p, e = there(house, "google")
    assert next(iter(e.spans())) == "2027-03-21"
    p.told(
        [e.id], lambda: p.change(e, {"start": e.start, "end": e.end, "tz": e.tz, "rule": "FREQ=WEEKLY", "until": ""})
    )
    house.settle()
    if fault:
        by_nobody(house, "events", "wall.1", set={"start": "2027-04-04T02:00", "end": "2027-04-04T02:30"})
        house.settle()
    assert [k for k, _ in verdict(house)] == (["edit lost"] if fault else [])


@pytest.mark.parametrize(
    "rule, first, to, good, bad",
    [
        ("BYMONTH=4;BYDAY=4TH", "2027-04-22", "2028-01-01", "BYMONTH=1;BYDAY=1SA", "BYMONTH=1;BYDAY=2SA"),
        ("BYMONTH=5;BYDAY=SU;BYSETPOS=2", "2027-05-09", "2027-03-26", "BYMONTH=3;BYDAY=4FR", "BYMONTH=3;BYDAY=-1FR"),
    ],
)
def test_a_yearly_weekday_moved_while_it_had_no_rule(rule: str, first: str, to: str, good: str, bad: str) -> None:
    """The same with the fourth Thursday of April: it becomes the first Saturday of January, as when a screen here
    moves it."""

    def ev(day: str, rule: str) -> stress.Ev:
        at = {"start": f"{day}T07:00", "end": f"{day}T07:30"}
        return stress.Ev(id="x", title="#1", location="", notes="", tz="Europe/Oslo", rule=rule, **at)

    a, moved = ev(first, f"FREQ=YEARLY;{rule}"), ev(to, "")
    edits = [
        stress.Said(1, "hub", "time", 0, 0, was=a, now=a),
        stress.Said(2, "outlook", "time", 0, 0, was=replace(a, rule=""), now=moved),
    ]
    got = stress.Oracle()._half_written("#1", edits)
    assert ev(to, f"FREQ=YEARLY;{good}").said()["time"] in got
    assert ev(to, f"FREQ=YEARLY;{bad}").said()["time"] not in got


@pytest.mark.parametrize("fault", [False, True])
def test_said_of_a_date_that_is_asleep_and_then_split_off(house: stress.House, fault: bool) -> None:
    """A phone cancels a date that the series does not reach any more. Then a split gives the later dates to another
    event, and the cancel with them: the first event may have that date again, and the second one must not."""
    day = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
    house.settle()
    house.check()
    base = house.store.rev
    say(house, "2", "wall.1", set={"rrule": WEEKS.format("530")})
    house.settle()
    house.check()
    dates(house, "3", day, who="phone", base=base, set={"cancelled": True})
    house.settle()
    house.check()
    say(house, "4", "wall.1", split="2027-05-18", to="wall.2", set={"title": "#2 Dinner"})
    house.settle()
    house.check()
    assert ("#2", day) in house.oracle.dreamt and ("#1", day) not in house.oracle.dreamt
    if fault:
        by_nobody(house, "overrides", f"wall.2@{day}", delete=True)
    for i, key in (("5", "wall.1"), ("6", "wall.2")):
        say(house, i, key, set={"rrule": WEEKS.format("630")})
    house.settle()
    assert bool(verdict(house)) == fault


@pytest.mark.parametrize("fault", [False, True])
def test_a_date_that_loses_its_second_name_in_the_instant(house: stress.House, fault: bool) -> None:
    """A screen here had named the date before; then Google writes our new title of the series over what a person calls
    it just then. What comes back is the older name, and that is the accepted limit, and not that an older one won."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=WEEKLY;COUNT=5", **DINNER})
    house.settle()
    house.check()
    dates(house, "2", "2027-05-18", set={"title": "#1 Own"})
    house.settle()
    house.now += 2000
    done = at_our_write(
        house,
        "google",
        b"summary",
        lambda p, e: p.change_date(e, "2027-05-18", e.dates["2027-05-18"] | {"title": "#1 Party"}),
        False,
    )
    say(house, "3", "wall.1", set={"title": "#1 Supper"})
    house.settle()
    assert done
    if fault:
        by_nobody(house, "overrides", "wall.1@2027-05-18", set={"title": "#1 Nobody"})
        house.settle()
    assert bool(verdict(house)) == fault
    assert house.oracle.limits == ({} if fault else {stress.INSTANT: 1})


@pytest.mark.parametrize("gave", ["", "Hall"])
def test_asleep_with_just_what_its_series_has(house: stress.House, gave: str) -> None:
    """A date gets the place that its series has by now, and then the series ends before it: nothing is lost if the
    store has no place of its own for it. Another place would be."""
    weekly(house)
    day = "2027-06-08"
    say(house, "3", "wall.1", set={"rrule": WEEKS.format("520")})
    house.settle()
    house.check()
    e = stress.read_hub(house.store, "wall.1")
    assert e is not None
    said = stress.Said(house.oracle.n, "outlook", f"{day} location", None, gave)
    house.oracle.said["#1"] = {said.part: [said]}
    house.oracle.stored["#1"] = {day: {"start": f"{day}T20:00", "end": f"{day}T21:00"}}
    assert bool(list(house.oracle._kept("#1", e, said.part, [said]))) == bool(gave)


def test_what_google_has_beside_a_shorter_series_is_not_lost(house: stress.House) -> None:
    """We end a series earlier, and in that instant a person names one of its later dates in Google. That does not undo
    the exceptions, so the name is there to be read, and has to be asleep here."""
    weekly(house)
    day = "2027-06-08"
    done = at_our_write(
        house,
        "google",
        b"recurrence",
        lambda p, e: p.change_date(e, day, stress.on_that(e, day) | {"title": "#1 Match"}),
        False,
    )
    say(house, "3", "wall.1", set={"rrule": WEEKS.format("530")})
    house.settle()
    assert done
    assert ("#1", f"{day} title") not in house.oracle.raced
    by_nobody(house, "overrides", f"wall.1@{day}", delete=True)
    house.settle()
    assert [k for k, _ in verdict(house)] == ["edit lost"]


@pytest.mark.parametrize("back", ["Bring the ball", "", "nobody said so"])
def test_brought_back_here_and_in_a_calendar(house: stress.House, back: str) -> None:
    """Deleted here with new notes; put back in Google as it was there, and here by its name. Either notes will do."""
    weekly(house)
    g, e = there(house, "google")
    was = g.keep(e)
    say(house, "3", "wall.1", set={"notes": "Bring the ball"})
    say(house, "4", "wall.1", delete=True)
    house.settle()
    g.told([e.id], lambda: g.restore(e.id, was))
    house.now += 2000
    say(house, "5", "wall.1", set={"title": "#1 Supper"})
    house.settle()
    by_nobody(house, "events", "wall.1", set={"notes": back})
    house.settle()
    house.oracle.deleted.clear()  # an event that was deleted in this round is judged only for being there
    assert bool(verdict(house)) == (back == "nobody said so")


def test_a_date_that_google_takes_along_to_another_day_is_not_lost(tmp_path: Path) -> None:
    """A Google that carries what dates have by their day in UTC has the name on the next day then. So nothing is lost
    there, and the limit for what Google leaves nothing of is not for it."""
    fixed = {**KIND, "rewrites": "moved", "amid": "0", "stamps": "later"}
    h = stress.House(tmp_path, 1, stress.Options(fixed, services=("google",)))
    h.trouble, h.quiet = 0.0, True
    day = "2027-06-08"
    say(h, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=DAILY;UNTIL=20270630T215959Z", **DINNER})
    h.settle()
    h.check()

    def act(p: Any, e: Any) -> None:
        p.change_date(e, day, stress.on_that(e, day) | {"title": "#1 Match"})

    done = at_our_write(h, "google", b"dateTime", act, False)
    say(h, "2", "wall.1", occurrence="2027-05-11", set={"start": "2027-05-12T01:15", "end": "2027-05-12T02:15"})
    h.settle()
    assert done
    assert stress.INSTANT_CARRIED not in {why for _, _, why in h.oracle.raced.values()}


@pytest.mark.parametrize("at", ["2027-06-09", "2027-06-16"])
def test_said_of_a_date_where_its_series_still_was(house: stress.House, at: str) -> None:
    """The wall moves a series by a day, from daily to daily: each day has a date still. In Google, that has not heard,
    somebody names one: that name is on the date after it, and on no other."""
    day = "2027-06-08"
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": "FREQ=DAILY;UNTIL=20270630T215959Z", **DINNER})
    house.settle()
    house.check()
    at_ = {"start": "2027-05-12T17:00", "end": "2027-05-12T18:00"}
    say(house, "2", "wall.1", occurrence="2027-05-11", set=at_)
    _, s = there(house, "google")
    new = replace(copy.deepcopy(s), dates={day: stress.on_that(s, day) | {"title": "#1 Match"}})
    house.oracle.note("google", {s.id: s}, {s.id: new})
    by_nobody(house, "overrides", f"wall.1@{at}", set={"title": "#1 Match"})
    house.settle()
    assert bool(verdict(house)) == (at != "2027-06-09")


@pytest.mark.parametrize("answered", [False, True])
def test_a_delete_without_an_answer_and_then_a_refused_one(house: stress.House, answered: bool) -> None:
    """Our delete gets no answer, and somebody saves the event as it is. The next try is refused for that: it says
    nothing of the first, and the event is back, for a person may have put it back. Not when there was no first one."""
    weekly(house)
    way, n = house.ways["apple"], []

    def plan(q: httpx.Request) -> str:
        if q.method != "DELETE" or n:
            return ""
        n.append(1)
        p, e = there(house, "apple")
        p.told([e.id], lambda: p.change(e, {"title": e.title}))
        return "" if answered else "before"

    way.plan = plan
    say(house, "3", "wall.1", delete=True)
    house.settle()
    assert n
    if answered:
        assert not house.store.all("events")
        by_nobody(house, "events", "wall.1", set={"title": "#1 Dinner"})
        house.settle()
        assert [k for k, _ in verdict(house)] == ["back"]
    else:
        assert "wall.1" in house.store.all("events")
        house.check()
        assert [x[0] for x in house.reappeared] == ["#1"]


@pytest.mark.parametrize("own", [False, True])
def test_cancelled_where_nobody_had_heard_of_a_split_at_the_first_date(house: stress.House, own: bool) -> None:
    """Cancelled in Outlook, and before that is read the event is deleted in Apple and split here from its first date,
    under another name: the cancel is for the new one. Not if a person had given that date there something since."""
    day = "2027-05-04"
    weekly(house, day, title="#1 Own")
    p, e = there(house, "outlook")
    p.told([e.id], lambda: p.cancel(e, day))
    say(house, "3", "wall.1", delete=True)
    say(house, "4", "wall.1", split=day, to="wall.2", set={"title": "#2 Cup"})
    if own:
        dates(house, "5", day, key="wall.2", set={"location": "Hall"})
    house.settle()
    by_nobody(house, "overrides", f"wall.2@{day}", set={"cancelled": True})
    house.settle()
    assert bool(verdict(house)) == own


def test_the_accepted_limits_are_told_with_how_many_are_fine() -> None:
    def one(seed: int, wrong: Any = (), instant: Any = ()) -> dict[str, Any]:
        return {"seed": seed, "wrong": wrong, "instant": instant, "raced edits": 100, "asked": 9, "seconds": 1.0}

    lost = [["#1", "2027-05-18 title", "it is None", stress.INSTANT_MOVE]]
    out = stress.summary([one(1), one(2), one(3, instant=lost * 2), one(4, [["double", "#1", "2 times"]], lost)])
    assert out["fine, and nothing lost in an accepted limit"] == 2
    assert out["fine, but something lost in an accepted limit"] == [3]
    limits = out["accepted limits, parts lost: how many, and for each 1,000 of those edits"]
    assert limits[stress.INSTANT_MOVE] == [3, 7.5] == limits["all of them"] and limits[stress.INSTANT_BLIND] == [0, 0.0]
    assert "3 of 4 households fine, 1 of these with something lost" in stress.in_short(out)
    assert "3, 7.5 per 1,000: what a person gave one date in Google" in stress.in_short(out)


def test_no_folder_is_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A household takes its folder away, also when it breaks; one whose process was killed is taken by the next."""
    monkeypatch.setattr(stress.tempfile, "tempdir", str(tmp_path))
    (tmp_path / "family-stress-999999999-abc").mkdir()
    mine = tmp_path / f"family-stress-{os.getpid()}-abc"
    mine.mkdir()
    assert not stress.family(1, 30, stress.Options({"daily": "0"}), lambda _: None)["wrong"]
    monkeypatch.setattr(stress.House, "round", lambda *_: 1 / 0)
    assert stress.family(1, 30, stress.Options({"daily": "0"}), lambda _: None)["wrong"]
    assert list(tmp_path.iterdir()) == [mine]


def test_the_two_verdicts() -> None:
    def of(*wrong: str, raced: dict[str, list[str]] | None = None) -> str:
        return stress.verdict_of({"wrong": [w.split("/") for w in wrong], "raced parts": raced or {}})

    one, day = "edit lost/#1/2027-05-04 title is", "2027-05-04"
    assert of() == "fine"
    assert of(one, "only here/#2/", raced={"#1": [f"{day} title"]}) == "not the same everywhere"
    assert "very part" in of(one, raced={"#1": [f"{day} title"]}) and "very part" in of(one, raced={"#1": [""]})
    for other in (f"{day} notes", "2027-05-05 title", "title"):
        assert "another part" in of(one, raced={"#1": [other]})
    assert "nothing was" in of(one, raced={"#2": [f"{day} title"]})
    assert "nothing was" in of(one, "double/#2/2 times", raced={"#1": [f"{day} title"]})
    base = {"asked": 9, "seconds": 1, "raced edits": 9, "raced parts": {"#1": [f"{day} title"]}}
    lost = {**base, "seed": 1, "wrong": [["edit lost", "#1", f"{day} title is"]]}
    out = stress.summary([lost, {**base, "seed": 2, "wrong": [["wall", "#1", ""]]}])
    assert out["verdict 1, not the same everywhere at rest"] == [2] and out["broken families"] == 2
    assert out["verdict 2, the same everywhere but an edit lost, back or wrong"] == {
        "that very part was edited in the same instant": [1]
    }
    assert out["edits in the same instant as a write of ours to that event"] == 18
    assert out["one household broken by such an instant for so many of them"] == 18


@pytest.mark.parametrize("home", stress.HOMES)
def test_every_way_an_app_writes_a_zone_in_a_file_means_the_same_moment(home: str) -> None:
    """Older names, neighbours, the names that Windows has, paths, an app's own names with their VTIMEZONE, and "Z"."""
    event = stress.Ev("1", "#1 Dinner", "", "", start="2027-07-06T18:00", end="2027-07-06T19:00", tz=home)
    names = [home, *stress.ALIASES[home], *stress.WINDOWS[home], *(f"{p}{home}" for p in stress.PATHS), "Z"]
    names += [n for n, z in stress.OWN_NAMES.items() if z == home]
    for name in names:
        text = stress.write_ics(event, "1", 1.8e9, "", name)
        assert ("BEGIN:VTIMEZONE" in text) == (name != "Z"), name
        read = stress.read_ics("1", text)
        assert stress.absolute(read.start, read.tz) == stress.absolute(event.start, home), name
        assert stress.absolute(read.end, read.tz) == stress.absolute(event.end, home), name
        for day in ("20270115T120000Z", "20270715T120000Z"):  # the file says what it means by the name
            if name != "Z":
                zone = dateutil.tz.tzical(io.StringIO(text)).get()
                at = datetime.strptime(day, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
                assert at.astimezone(zone).utcoffset() == at.astimezone(ZoneInfo(home)).utcoffset(), (name, day)


@pytest.mark.parametrize("rrule", ["", WEEKS.format("630")])
@pytest.mark.parametrize("service", stress.SERVICES)
def test_an_event_that_is_opened_and_saved_as_it_is(house: stress.House, service: str, rrule: str) -> None:
    """In each way that the service's apps have to say the zone. Nothing is changed by it, and nothing flagged."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", "rrule": rrule, **DINNER})
    house.settle()
    house.check()
    was = stress.read_hub(house.store, "wall.1").said()
    p, e = there(house, service)
    ways = [w for w in p.spellings(e, None) if w not in ("GB", "Japan")]
    assert len(ways) > 2
    for way in ways:
        there(house, service)[0].save_again(there(house, service)[1], None, "", way)
        house.settle()
        house.check()
        assert stress.read_hub(house.store, "wall.1").said() == was, way


@pytest.mark.parametrize("fault", ["", "an hour late", "the end only", "another day"])
@pytest.mark.parametrize("day", ["", "2027-06-08"])
def test_an_edit_gives_the_very_times_that_it_names(house: stress.House, day: str, fault: str) -> None:
    weekly(house)
    apply, named = house.store.apply, {"start": "2027-06-08T09:00", "end": "2027-06-08T10:00"}
    late = {"an hour late": {"start": "2027-06-08T10:00", "end": "2027-06-08T11:00"},
            "the end only": {"end": "2027-06-08T10:30"},
            "another day": {"start": "2027-06-09T09:00", "end": "2027-06-09T10:00"}}.get(fault, {})  # fmt: skip

    def wrong(who: str, ops: list[dict[str, Any]], **more: Any) -> Any:
        return apply(who, [{**op, "set": op["set"] | late} for op in ops], **more)

    house.store.apply = wrong  # type: ignore[method-assign]
    op = {"id": "9", "key": "wall.1", "set": {**named, "all_day": False}}
    op |= {"coll": "overrides", "key": f"wall.1@{day}"} if day else {"coll": "events"}
    if fault:
        with pytest.raises(stress.Broken, match="not done"):
            house.said_here("wall", op)
    else:
        house.said_here("wall", op)


@pytest.mark.parametrize("fault", ["", "lost", "twice", "another title"])
@pytest.mark.parametrize("what", ["the home", "a calendar"])
def test_what_changes_no_event(house: stress.House, what: str, fault: str) -> None:
    """The home moves to another zone, or a calendar is unlinked and linked again."""
    weekly(house, "2027-06-08", title="#1 Own")

    def do() -> None:
        if what == "the home":
            house.move_home()
        else:
            house.link_again("google")
            house.settle()
        if fault == "lost":
            by_nobody(house, "events", "wall.1", delete=True)
        elif fault == "twice":
            by_nobody(house, "events", "wall.9", set={"title": "#1 Dinner", "rrule": WEEKS.format("630"), **DINNER})
        elif fault:
            by_nobody(house, "events", "wall.1", set={"title": "#1 Other"})

    if fault:
        with pytest.raises(stress.Broken):
            house.at_peace(what, do)
    else:
        house.at_peace(what, do)
        house.check()


@pytest.mark.parametrize("service", stress.SERVICES)
def test_a_calendar_that_can_only_be_read_for_a_while(house: stress.House, service: str) -> None:
    """Each write is refused as the service does it. What was said here meanwhile gets there afterwards."""
    weekly(house)
    house.may_write(service, False)
    say(house, "8", "wall.1", set={"title": "#1 Other"})
    for _ in range(3):
        house.now += 2000
        house.step(service)
    _p, e = there(house, service)
    assert e.title == "#1 Dinner"
    house.may_write(service, True)
    house.settle()
    house.check()
    assert there(house, service)[1].title == "#1 Other"


@pytest.mark.parametrize("service", stress.SERVICES)
def test_a_date_saved_as_it_is_and_its_series_in_another_zone(house: stress.House, service: str) -> None:
    """The date was given its own times, just those of its series. Then an app gives the series the same moments in
    another zone. That the date is at the same time on the clock there is another moment, and nobody said so."""
    day = "2027-06-08"
    weekly(house)
    e = stress.read_hub(house.store, "wall.1")
    hours = {"start": f"{day}{e.start[10:]}", "end": f"{day}{e.end[10:]}"}
    dates(house, "3", day, set=hours)
    house.settle()
    house.check()
    house.now += 2000
    p, e = there(house, service)
    put = {k: stress.convert(getattr(e, k), e.tz, "Europe/London") for k in ("start", "end")}
    p.told([e.id], lambda: p.change(e, put | {"tz": "Europe/London", "rule": e.rule}))
    house.settle()
    assert stress.read_hub(house.store, "wall.1").tz == "Europe/London"
    fault = {"id": "x", "coll": "overrides", "key": f"wall.1@{day}", "set": hours}
    house.store.apply("x", [fault], now=house.now, tz="Europe/London")
    house.settle()
    found = verdict(house)
    assert any(kind == "changed by nobody" and f"{day} time" in words for kind, words in found), found


@pytest.mark.parametrize("fault", [False, True])
def test_a_date_that_a_person_gave_an_empty_text(house: stress.House, fault: bool) -> None:
    """It is empty from then on, also where its series has one: to have the series' own again is another thing."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, "rrule": "FREQ=WEEKLY;COUNT=9", "notes": "Cake"})
    house.settle()
    assert not verdict(house)
    day = list(stress.read_hub(house.store, "wall.1").spans())[2]
    p, e = there(house, "apple")
    p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | {"notes": ""}))
    house.settle()
    if fault:
        by_nobody(house, "overrides", f"wall.1@{day}", delete=True)
        house.settle()
    assert ("edit lost" in {kind for kind, _ in verdict(house)}) is fault


@pytest.mark.parametrize("fault", [False, True])
@pytest.mark.parametrize("service", stress.SERVICES)
def test_a_person_takes_back_what_came_from_here(house: stress.House, service: str, fault: bool) -> None:
    """Who undoes what had arrived from another side has seen it: theirs is the last word, though the value is old."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER})
    house.settle()
    assert not verdict(house)
    say(house, "2", "wall.1", set={"title": "#1 Supper"})
    house.settle()
    p, e = there(house, service)
    assert e.title == "#1 Supper"
    p.told([e.id], lambda: p.change(e, {"title": "#1 Dinner"}))
    house.settle()
    if fault:
        by_nobody(house, "events", "wall.1", set={"title": "#1 Supper"})
        house.settle()
    assert ("edit lost" in {kind for kind, _ in verdict(house)}) is fault


@pytest.mark.parametrize(("rule", "said"), [("FREQ=WEEKLY;BYDAY=TU;COUNT=9", False), ("FREQ=WEEKLY;COUNT=8", True)])
def test_the_parts_of_a_rule_in_another_order_are_the_same(house: stress.House, rule: str, said: bool) -> None:
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, "rrule": "FREQ=WEEKLY;COUNT=9;BYDAY=TU"})
    house.settle()
    assert not verdict(house)
    by_nobody(house, "events", "wall.1", set={"rrule": rule})
    house.settle()
    assert bool(verdict(house)) is said


@pytest.mark.parametrize("fault", [False, True])
def test_moves_lost_to_a_save_with_only_another_zone(house: stress.House, fault: bool) -> None:
    """Two calendars moved it; a screen that still shows the old time then saves that in another zone. That is no new
    time (docs/family.md), so it is not one of the values that may stand."""
    start = {"start": "2027-10-17T20:00", "end": "2027-10-17T20:30", "tz": "America/New_York", "all_day": False}
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **start})
    house.settle()
    assert not verdict(house)
    shown = house.store.rev
    for service, hour in (("google", "08"), ("apple", "09")):
        p = house.people[service]
        ((_, e),) = p.all().items()
        put = {"start": f"2027-10-20T{hour}:00", "end": f"2027-10-20T{hour}:30", "tz": e.tz, "rule": ""}
        p.told([e.id], lambda p=p, e=e, put=put: p.change(e, put))
        house.now += 2000
    house.settle()
    same = {"start": "2027-10-18T02:00", "end": "2027-10-18T02:30", "tz": "Europe/Oslo"}
    op = {"id": "2", "coll": "events", "key": "wall.1", "set": same, "base": shown}
    if fault:  # a store that does not look at what the screen had seen
        apply = house.store.apply

        def blind(who: str, ops: list[dict[str, Any]], **more: Any) -> Any:
            return apply(who, [{k: v for k, v in o.items() if k != "base"} for o in ops], **more)

        house.store.apply = blind  # type: ignore[method-assign]
    house.said_here("wall", op)
    house.settle()
    found = {kind for kind, _ in verdict(house)}
    assert found == ({"edit lost"} if fault else set())


@pytest.mark.parametrize("fault", [False, True])
@pytest.mark.parametrize("rested", [False, True])
def test_a_text_named_for_one_date_is_its_own(house: stress.House, rested: bool, fault: bool) -> None:
    """A page saves a date with all that it shows. Its notes are those of the series, and stay when that gets others."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, "rrule": "FREQ=WEEKLY;COUNT=9", "notes": "Cake"})
    house.settle()
    assert not verdict(house)
    day = list(stress.read_hub(house.store, "wall.1").spans())[2]
    op = {"id": "2", "coll": "overrides", "key": f"wall.1@{day}", "set": {"title": "#1 Own", "notes": "Cake"}}
    house.said_here("phone", op)
    if rested:
        house.settle()
        assert not verdict(house)
    say(house, "3", "wall.1", set={"notes": "Pie"})
    by_nobody(house, "overrides", f"wall.1@{day}", set={"notes": "Pie" if fault else "Cake"})
    house.settle()
    assert ("edit lost" in {kind for kind, _ in verdict(house)}) is fault


@pytest.mark.parametrize(("end", "fine"), [(21, True), (27, True), (None, False), (28, False), (13, False)])
@pytest.mark.parametrize("rule", ["FREQ=WEEKLY;INTERVAL=2", "FREQ=DAILY"])
def test_ended_there_and_another_rule_here(house: stress.House, rule: str, end: int | None, fine: bool) -> None:
    """Neither had heard of the other. Both stand: the new rule, up to the last day that was given there (the 22nd)."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, "rrule": "FREQ=WEEKLY"})
    house.settle()
    assert not verdict(house)
    days = list(stress.read_hub(house.store, "wall.1").spans())
    p = house.people["google"]
    (e,) = p.all().values()
    p.told([e.id], lambda: p.split(e, days[4], None))
    say(house, "2", "wall.1", set={"rrule": rule})
    if end is not None:
        last = datetime.fromisoformat(days[0]) + timedelta(days=end)
        rule += f";UNTIL={last:%Y%m%d}T215959Z"
    house.settle()
    by_nobody(house, "events", "wall.1", set={"rrule": rule})
    house.settle()
    assert ("edit lost" in {kind for kind, _ in verdict(house)}) is not fine


@pytest.mark.parametrize(("after", "title"), [(3, "#1 Dinner"), (6, "#1 Dinner"), (3, "#1 Lunch")])
def test_the_old_text_for_a_date_in_google_just_after_ours(house: stress.House, after: int, title: str) -> None:
    """Within 5 s it cannot be told from what Google leaves there itself. Later, or another text: never lost."""
    say(house, "1", "wall.1", set={"title": "#1 Dinner", **DINNER, "rrule": "FREQ=WEEKLY;COUNT=9"})
    house.settle()
    assert not verdict(house)
    day = list(stress.read_hub(house.store, "wall.1").spans())[2]
    say(house, "2", "wall.1", set={"title": "#1 Supper"})
    house.step("google")
    house.now += after
    p = house.people["google"]
    (e,) = p.all().values()
    p.told([e.id], lambda: p.change_date(e, day, stress.on_that(e, day) | {"title": title}))
    house.settle()
    by_nobody(house, "overrides", f"wall.1@{day}", set={"title": None})
    house.settle()
    limit = after == 3 and title == "#1 Dinner"
    if limit:
        house.check()
    else:
        assert "edit lost" in {kind for kind, _ in verdict(house)}
    assert house.oracle.limits == ({stress.INSTANT_OLD: 1} if limit else {})


def test_what_was_named_of_a_date_is_taken_back(house: stress.House) -> None:
    """A page saves a date with all that it shows, so nothing is to be seen of it. And then gives the date up."""
    put = {"title": "#1 Dinner", **DINNER, "rrule": "FREQ=WEEKLY;COUNT=9", "notes": "Cake"}
    say(house, "1", "wall.1", set=put)
    house.settle()
    day = list(stress.read_hub(house.store, "wall.1").spans())[2]
    one = {"id": "2", "coll": "overrides", "key": f"wall.1@{day}"}
    house.said_here("phone", one | {"set": {"title": "#1 Dinner", "notes": "Cake"}})
    house.said_here("phone", one | {"id": "3", "delete": True})
    say(house, "4", "wall.1", set={"notes": "Pie"})
    house.settle()
    assert not verdict(house)


@pytest.mark.parametrize("fault", [False, True])
def test_deleted_put_back_and_deleted_again(house: stress.House, fault: bool) -> None:
    """All of it here, and nobody else touched it: it is gone."""
    put = {"title": "#1 Dinner", **DINNER}
    say(house, "1", "wall.1", set=put)
    house.settle()
    assert not verdict(house)
    say(house, "2", "wall.1", delete=True)
    say(house, "3", "wall.1", set=put)
    say(house, "4", "wall.1", delete=True)
    if fault:
        by_nobody(house, "events", "wall.1", set=put)
    house.settle()
    assert ("back" in {kind for kind, _ in verdict(house)}) is fault
