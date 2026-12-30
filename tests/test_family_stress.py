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

from chairframe.family import caldav, google
from chairframe.family import sync as sync_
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
    ((_, late),) = way.late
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
        assert house.oracle.silent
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
