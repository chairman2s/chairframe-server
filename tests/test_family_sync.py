"""The merge between the store and linked calendars (family/sync.py), one hard case at a time."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from family_fakes.caldav_fake import FakeDav, ics

from chairframe.family import ical
from chairframe.family.model import Series, ServerClock
from chairframe.family.series import canon
from chairframe.family.store import Store
from chairframe.family.sync import Report, Syncer, merge, units

HOME = "Europe/Oslo"
T0 = 1_798_466_400.0


class House:
    """A store and calendars linked to it, with one clock for all that a test moves."""

    def __init__(self, path: Path) -> None:
        self.path, self.now = path, T0
        self.davs: dict[str, FakeDav] = {}
        self.open()
        self.edit("settings", "family", tz=HOME)

    def open(self) -> None:
        """As after a restart."""
        self.store = Store(self.path / "family.sqlite3", clock=self.clock, durable=False)
        self.sync = Syncer(self.store, self.path, {"fake": lambda a: self.davs[a.calendar].service()}, self.clock)

    def restart(self) -> None:
        self.store.close()
        self.open()

    def clock(self) -> float:
        return self.now

    def link(self, name: str = "a", person: str = "", mirror: bool = True, **kw: Any) -> tuple[FakeDav, str]:
        dav = self.davs[name] = FakeDav(self.clock, **kw)
        return dav, self.sync.add_account("fake", name, name.upper(), person=person, mirror=mirror)

    def edit(self, coll: str, key: str, **values: Any) -> None:
        self.now += 1
        (out,) = self.store.apply("wall", [{"coll": coll, "key": key, "set": values}])
        assert "error" not in out, out

    def delete(self, coll: str, key: str) -> None:
        self.now += 1
        (out,) = self.store.apply("wall", [{"coll": coll, "key": key, "delete": True}])
        assert "error" not in out, out

    def football(self, key: str = "e1", **more: Any) -> None:
        fields = {"title": "Football", "start": "2027-01-05T17:00", "end": "2027-01-05T18:00", "tz": HOME}
        self.edit("events", key, **{**fields, "rrule": "FREQ=WEEKLY;COUNT=10", **more})

    def step(self, account: str) -> Report:
        self.now += 1
        return self.sync.step(account)

    def settle(self, rounds: int = 6) -> None:
        """Until a round over all calendars does nothing, which it must soon, and then nothing again."""
        keys = [a["key"] for a in self.sync.accounts()]
        for _ in range(rounds):
            if all([self.step(k).quiet for k in keys]):
                break
        else:
            raise AssertionError(f"no peace: {self.sync.accounts()}")
        writes = [d.writes for d in self.davs.values()]
        assert all([self.step(k).quiet for k in keys])
        assert writes == [d.writes for d in self.davs.values()]

    def hub(self) -> dict[str, Series]:
        out = {}
        for key, e in self.store.all("events").items():
            s = Series(**{f: e.get(f) or "" for f in ("title", "start", "end", "tz", "location", "notes", "rrule")})
            s.overrides, s.second = self.store.overrides(key), e.get("second") or []
            c = canon(s, HOME)
            assert c
            out[key] = c
        return out

    def there(self, name: str = "a") -> list[Series]:
        found = [canon(s, HOME) for s in self.davs[name].series().values()]
        return sorted((s for s in found if s), key=repr)

    def same(self) -> list[Series]:
        """Settles, and all have the same: what that is."""
        self.settle()
        here = sorted(self.hub().values(), key=repr)
        for name in self.davs:
            assert self.there(name) == here, name
        return here

    def one(self) -> Series:
        (s,) = self.same()
        return s


@pytest.fixture
def house(tmp_path: Path) -> House:
    return House(tmp_path)


def href(dav: FakeDav) -> str:
    (h,) = dav.events()
    return h


def set_(**values: Any) -> Callable[[Series], None]:
    def change(s: Series) -> None:
        for k, v in values.items():
            setattr(s, k, v)

    return change


# -- both ways ---------------------------------------------------------------------------------------------------------


def test_new_events_go_both_ways(house: House) -> None:
    house.football()
    dav, _a = house.link(person="p1")
    house.edit("people", "p1", name="Ida")
    dav.put(ics("UID:u1\nSUMMARY:Dentist\nDTSTART:20270107T090000Z\nDTEND:20270107T093000Z"))
    assert [s.title for s in house.same()] == ["Dentist", "Football"]
    (new,) = set(house.hub()) - {"e1"}
    assert house.store.get("events", new)["people"] == ["p1"]  # from a person's calendar: theirs
    assert "people" not in house.store.get("events", "e1")
    (account,) = house.sync.accounts()
    assert (account["state"], account["problem"], account["events"]) == ("ok", "", 2)


def test_different_fields_both_get_their_way(house: House) -> None:
    house.football()
    dav, _ = house.link()
    house.same()
    house.edit("events", "e1", title="Match")
    dav.edit(href(dav), set_(location="Hall", start="2027-01-05T19:00", end="2027-01-05T20:00"))
    house.edit("events", "e1", notes="Shoes")
    s = house.one()
    assert (s.title, s.location, s.notes, s.start) == ("Match", "Hall", "Shoes", "2027-01-05T19:00")


@pytest.mark.parametrize("skew", [-10_000, 0, 10_000])
@pytest.mark.parametrize("hub_last", [True, False])
def test_the_same_field_ends_as_one_of_the_two(house: House, skew: int, hub_last: bool) -> None:
    house.football()
    dav, _ = house.link()
    house.same()
    dav.clock = lambda: house.now + skew

    def there() -> None:
        house.now += 5
        dav.edit(href(dav), set_(title="Theirs"))

    if not hub_last:
        house.edit("events", "e1", title="Ours")
    there()
    if hub_last:
        house.now += 5
        house.edit("events", "e1", title="Ours")
    title = house.one().title
    assert title in ("Ours", "Theirs")
    if skew == 0:
        assert title == ("Ours" if hub_last else "Theirs")


def test_the_same_field_at_the_same_second(house: House) -> None:
    house.football()
    dav, _ = house.link()
    house.same()
    house.edit("events", "e1", title="Ours")
    dav.edit(href(dav), set_(title="Theirs"))
    assert house.one().title == "Theirs"


def test_the_newest_wins_between_two_calendars_too(house: House) -> None:
    house.football()
    a_dav, _ = house.link("a")
    b_dav, _b = house.link("b")
    house.same()
    house.now += 60
    b_dav.edit(href(b_dav), set_(title="Early"))
    house.now += 60
    a_dav.edit(href(a_dav), set_(title="Late"))
    house.now += 60
    assert house.one().title == "Late"  # though b is read last


def test_an_edit_beats_a_delete(house: House) -> None:
    house.football("e1")
    house.football("e2")
    dav, _ = house.link()
    house.same()
    house.delete("events", "e1")
    dav.edit(next(h for h in dav.events() if "e1" in h), set_(title="Kept here"))
    dav.remove(next(h for h in dav.events() if "e2" in h))
    house.edit("events", "e2", title="Kept there")
    assert {k: s.title for k, s in house.hub().items()} == {"e2": "Kept there"}
    assert [s.title for s in house.same()] == ["Kept here", "Kept there"]
    assert set(house.hub()) == {"e1", "e2"}


def test_deletes_go_both_ways(house: House) -> None:
    for k in ("e1", "e2", "e3"):
        house.football(k, title=k)
    dav, _ = house.link()
    house.same()
    house.delete("events", "e1")
    dav.remove(next(h for h in dav.events() if "e2" in h))
    assert [s.title for s in house.same()] == ["e3"]


# -- answers that get lost, and crashes --------------------------------------------------------------------------------


@pytest.mark.parametrize("then", ["nothing", "edit here", "edit there", "delete here", "delete there"])
@pytest.mark.parametrize("what", ["create", "update", "delete"])
@pytest.mark.parametrize("crash", [False, True])
def test_a_write_whose_answer_was_lost(house: House, what: str, then: str, crash: bool) -> None:
    dav, a = house.link()
    if what != "create":
        house.football()
        house.same()
    if what == "delete":
        house.delete("events", "e1")
    else:
        house.football(title="Match")
    dav.fault = lambda m, p: "after" if m in ("PUT", "DELETE") else None
    assert house.step(a).failed
    dav.fault = lambda m, p: None
    if crash:
        house.restart()
    if then == "edit here":
        house.edit("events", "e1", title="Later", start="2027-01-05T17:00")
    elif then == "delete here":
        house.delete("events", "e1")
    elif then == "edit there" and dav.events():
        dav.edit(href(dav), set_(title="Later"))
    elif then == "delete there" and dav.events():
        dav.remove(href(dav))
    titles = [s.title for s in house.same()]
    if then == "edit here" or (then == "edit there" and what != "delete"):
        assert titles == ["Later"]
    elif what == "create" and then == "delete here":  # someone may have deleted it there and put it back: it stays
        assert titles == ["Match"]
        house.delete("events", "e1")
        assert house.same() == []
    elif what == "delete" or then.startswith("delete"):
        assert titles in ([], ["Match"]) if then == "delete there" else titles == []
    else:
        assert titles == ["Match"]


def test_a_crash_between_the_write_and_saving_it(house: House, monkeypatch: pytest.MonkeyPatch) -> None:
    from chairframe.family import sync

    dav, a = house.link()
    house.football()

    def crash(*_: Any) -> bool:
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(sync._Run, "_landed", crash)
        with pytest.raises(KeyboardInterrupt):
            house.step(a)
    assert len(dav.events()) == 1
    house.restart()
    house.edit("events", "e1", title="Match")
    assert house.one().title == "Match" and len(dav.events()) == 1


def test_an_edit_here_while_the_write_is_in_the_air(house: House) -> None:
    dav, _ = house.link()
    house.football()

    def meanwhile(method: str, path: str) -> None:
        if method == "PUT" and house.store.get("events", "e1")["title"] == "Football":
            house.edit("events", "e1", title="Match")

    dav.fault = meanwhile
    assert house.one().title == "Match"


def test_edits_there_each_time_we_write(house: House) -> None:
    """412 again and again: what they change is merged each time, and it ends when they stop."""
    house.football()
    dav, _a = house.link()
    house.same()
    n = 0

    def busy(method: str, path: str) -> None:
        nonlocal n
        if method == "PUT" and n < 20:
            n += 1
            dav.edit(href(dav), set_(location=f"Room {n}"))

    dav.fault = busy
    house.edit("events", "e1", title="Match")
    house.settle(10)
    s = house.one()
    assert (s.title, s.location, n) == ("Match", "Room 20", 20)


def test_a_lost_token_reads_everything(house: House) -> None:
    for k in "abcd":
        house.football(k, title=k)
    dav, _ = house.link()
    house.same()
    for k, change in (("a", None), ("b", set_(title="B2"))):
        h = next(h for h in dav.events() if h.endswith(f"/{k}.ics"))
        dav.edit(h, change) if change else dav.remove(h)
    house.edit("events", "c", title="C2")
    dav.put(ics("UID:n\nSUMMARY:new\nDTSTART:20270107T090000Z"))
    dav.expire()
    assert [s.title for s in house.same()] == ["B2", "C2", "d", "new"]


def test_deleted_and_made_again(house: House) -> None:
    dav, _ = house.link()
    text = ics("UID:u1\nSUMMARY:One\nDTSTART:20270107T090000Z")
    dav.put(text)
    assert house.one().title == "One"
    dav.remove(href(dav))
    assert house.same() == []
    dav.put(text.replace("One", "Two"), "another-name.ics")
    assert house.one().title == "Two"
    # Moved to another file name between two looks
    dav.remove(href(dav))
    dav.put(text.replace("One", "Three"), "third.ics")
    house.edit("events", next(iter(house.hub())), notes="Kept")
    s = house.one()
    assert (s.title, s.notes) == ("Three", "Kept")


# -- single dates ------------------------------------------------------------------------------------------------------


def test_single_dates_from_here(house: House) -> None:
    house.football()
    house.link()
    house.edit("overrides", "e1@2027-01-12", start="2027-01-13T10:00", people=["p1"])
    house.edit("overrides", "e1@2027-01-19", cancelled=True)
    s = house.one()
    moved = {"start": "2027-01-13T10:00", "end": "2027-01-13T11:00"}
    assert s.overrides == {"2027-01-12": moved, "2027-01-19": {"cancelled": True}}
    house.delete("overrides", "e1@2027-01-12")
    house.edit("overrides", "e1@2027-01-19", cancelled=False)
    assert house.one().overrides == {}


def test_single_dates_from_there(house: House) -> None:
    house.football()
    dav, _ = house.link()
    house.same()
    house.edit("overrides", "e1@2027-01-12", people=["p1"])  # not told to the calendars
    house.settle()

    def change(s: Series) -> None:
        s.overrides["2027-01-12"] = {"title": "Cup", "start": "2027-01-12T09:00", "end": "2027-01-12T10:00"}
        s.overrides["2027-01-19"] = {"cancelled": True}
        s.overrides["2027-01-26"] = {"location": "Hall"}

    dav.edit(href(dav), change)
    assert set(house.one().overrides) == {"2027-01-12", "2027-01-19", "2027-01-26"}
    dav.edit(href(dav), set_(overrides={"2027-01-12": {"title": "Cup"}}))
    assert house.one().overrides == {"2027-01-12": {"title": "Cup"}}
    dav.edit(href(dav), set_(overrides={}))
    assert house.one().overrides == {}
    assert house.store.get("overrides", "e1@2027-01-12") == {"people": ["p1"]}


def test_single_dates_from_both_at_once(house: House) -> None:
    house.football()
    house.edit("overrides", "e1@2027-01-12", title="Cup")
    dav, _ = house.link()
    house.same()
    house.edit("overrides", "e1@2027-01-12", location="Hall")
    house.edit("overrides", "e1@2027-01-19", cancelled=True)
    house.edit("overrides", "e1@2027-01-26", cancelled=True)

    def change(s: Series) -> None:
        s.overrides["2027-01-12"] = {"start": "2027-01-12T09:00", "end": "2027-01-12T10:00"}
        s.overrides["2027-01-19"] = {"title": "Edited"}
        s.overrides["2027-02-02"] = {"cancelled": True}

    dav.edit(href(dav), change)
    assert house.one().overrides == {
        "2027-01-12": {"location": "Hall", "start": "2027-01-12T09:00", "end": "2027-01-12T10:00"},
        "2027-01-19": {"title": "Edited"},  # an edit beats taking the date away
        "2027-01-26": {"cancelled": True},
        "2027-02-02": {"cancelled": True},
    }


@pytest.mark.parametrize("side", ["here", "there"])
def test_a_new_time_for_the_series_leaves_its_single_dates(house: House, side: str) -> None:
    house.football()
    house.edit("overrides", "e1@2027-01-12", title="Cup")
    house.edit("overrides", "e1@2027-01-19", start="2027-01-20T10:00", end="2027-01-20T11:00")
    house.edit("overrides", "e1@2027-01-26", cancelled=True)
    dav, _ = house.link()
    before = house.one().overrides
    if side == "here":
        house.edit("events", "e1", start="2027-01-05T19:30", end="2027-01-05T20:30")
    else:
        dav.edit(href(dav), set_(start="2027-01-05T19:30", end="2027-01-05T20:30"))
    s = house.one()
    assert s.start == "2027-01-05T19:30" and s.overrides == before


@pytest.mark.parametrize("side", ["here", "there"])
def test_dates_a_new_rule_does_not_have_sleep(house: House, side: str) -> None:
    house.football()
    house.edit("overrides", "e1@2027-01-12", title="Cup")
    house.edit("overrides", "e1@2027-01-19", title="Final")
    dav, _ = house.link()
    house.same()
    if side == "here":
        house.edit("events", "e1", rrule="FREQ=WEEKLY;INTERVAL=2")
    else:
        dav.edit(href(dav), set_(rrule="FREQ=WEEKLY;INTERVAL=2"))
    assert house.one().overrides == {"2027-01-19": {"title": "Final"}}
    assert house.store.get("overrides", "e1@2027-01-12") == {"title": "Cup"}
    house.edit("events", "e1", rrule="FREQ=WEEKLY")
    assert set(house.one().overrides) == {"2027-01-12", "2027-01-19"}


def test_this_and_later_here_meets_an_edit_there(house: House) -> None:
    house.football()
    dav, _ = house.link()
    house.same()
    split = {"coll": "events", "key": "e1", "split": "2027-01-19", "to": "e9", "set": {"title": "Handball"}}
    house.store.apply("wall", [split])
    dav.edit(href(dav), lambda s: s.overrides.update({"2027-01-26": {"location": "Hall"}}))
    house.same()
    assert house.hub()["e9"].overrides == {"2027-01-26": {"location": "Hall"}}
    assert house.hub()["e1"].overrides == {}


@pytest.mark.parametrize("what", ["title", "date", "cancel", "rule", "time", "delete", "nothing"])
def test_all_dates_given_to_another_event_here_meets_an_edit_there(house: House, what: str) -> None:
    """A split on the first date: the event is gone here and another is in its place. The store sends edits of the old
    one on to it, so the old key does not come back."""
    house.football(rrule="FREQ=WEEKLY")
    house.edit("overrides", "e1@2027-01-12", title="Cup")
    dav, _ = house.link()
    house.same()
    split = {"coll": "events", "key": "e1", "split": "2027-01-05", "to": "e9", "set": {"location": "Hall"}}
    house.store.apply("wall", [split])
    changes = {
        "title": set_(title="Match"),
        "date": lambda s: s.overrides.update({"2027-01-19": {"title": "Final"}}),
        "cancel": lambda s: s.overrides.update({"2027-01-12": {"cancelled": True}}),
        "rule": set_(rrule="", overrides={}),
        "time": set_(start="2027-01-05T19:00", end="2027-01-05T20:00"),
    }
    old = href(dav)
    if what == "delete":
        dav.remove(old)
    elif what != "nothing":
        dav.edit(old, changes[what])
    s = house.one()
    assert set(house.hub()) == {"e9"} and s.location == "Hall"
    assert s.title == ("Match" if what == "title" else "Football")
    assert s.rrule == ("" if what == "rule" else "FREQ=WEEKLY")
    assert s.start[11:] == ("19:00" if what == "time" else "17:00")
    dates = {"2027-01-12": {"title": "Cup"}}
    if what == "date":
        dates["2027-01-19"] = {"title": "Final"}
    elif what == "cancel":
        dates = {"2027-01-12": {"cancelled": True}}
    assert s.overrides == ({} if what == "rule" else dates)


def test_a_series_split_once_and_deleted_later_meets_an_edit_there(house: House) -> None:
    """It starts after the split by now, but it has not become the other event: the edit must not go there."""
    house.football(rrule="FREQ=WEEKLY")
    dav, _ = house.link()
    other, _ = house.link("b")
    split = {"coll": "events", "key": "e1", "split": "2027-02-02", "to": "e9", "set": {"title": "Later"}}
    house.store.apply("wall", [split])
    house.edit("events", "e1", start="2027-03-02T17:00", end="2027-03-02T18:00", rrule="FREQ=WEEKLY;COUNT=5")
    assert [s.title for s in house.same()] == ["Football", "Later"]
    before = house.hub()["e9"]
    house.store.apply("wall", [{"coll": "events", "key": "e1", "delete": True}])
    house.now += 5
    dav.edit(next(h for h, (_, t) in dav.events().items() if "SUMMARY:Football" in t), set_(notes="Bring shoes"))
    assert [(s.title, s.notes) for s in house.same()] == [("Football", "Bring shoes"), ("Later", "")]
    assert house.hub()["e9"] == before and len(other.events()) == 2


def test_an_event_whose_create_got_no_answer_is_edited_there_and_here(house: House) -> None:
    """The clock there is slow: only what was sent tells who changed what."""
    house.football()
    dav, a = house.link()
    dav.fault = lambda m, p: "after" if m == "PUT" else None
    house.step(a)
    dav.fault = lambda m, p: None
    house.edit("events", "e1", title="Ours")
    house.now -= 3000
    dav.edit(href(dav), set_(location="Theirs"))
    house.now += 7200
    s = house.one()
    assert (s.title, s.location) == ("Ours", "Theirs")


def test_a_meeting_that_stayed_there_is_not_made_twice(tmp_path: Path) -> None:
    from test_family_converge import Outlook

    house = House(tmp_path)
    there = Outlook(house.clock)
    house.sync.services["outlook"] = lambda _: there.service()
    a = house.sync.add_account("outlook", "", "Outlook")
    when = {
        "start": {"dateTime": "2027-01-07T09:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2027-01-07T10:00:00", "timeZone": "UTC"},
    }
    there.o.person_makes(subject="Meeting", isOrganizer=False, **when)

    def rounds() -> None:
        for _ in range(3):
            house.now += 90
            assert house.step(a).state == "ok"

    rounds()
    (key,) = house.hub()
    house.store.apply("wall", [{"coll": "events", "key": key, "delete": True}])
    rounds()
    assert not house.hub()
    house.edit("events", key, title="Meeting, really")
    rounds()
    assert len(there.o.live()) == 1 and [s.title for s in house.hub().values()] == ["Meeting, really"]
    assert "1 event is" in house.sync.accounts()[0]["problem"]


def test_a_meeting_that_may_not_be_deleted_there_is_told_and_asked_for_seldom(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Refused(Exception):
        read_only = True

    house.football()
    house.football("e2")
    _, a = house.link()
    house.same()
    tried = []

    def never(remote: Any) -> None:
        tried.append(remote)
        raise Refused("Only the person who made this invitation can change it.")

    monkeypatch.setattr(house.sync._made[a], "delete", never)
    house.store.apply("wall", [{"coll": "events", "key": "e1", "delete": True}])
    for _ in range(4):
        house.now += 90
        assert house.step(a).state == "ok"
    with house.store.transaction() as db:
        db.execute("UPDATE sync_accounts SET token=NULL")  # everything is read again
    house.step(a)
    assert len(tried) == 1 and list(house.hub()) == ["e2"] and len(house.there()) == 2
    assert "Only the person who made" in house.sync.accounts()[0]["problem"]
    house.now += 7 * 3600
    house.step(a)
    assert len(tried) == 2


def test_a_meeting_deleted_after_a_split_stays_away_and_is_not_doubled(tmp_path: Path) -> None:
    """Its key leads to another event by now, and it cannot be deleted in Outlook."""
    from test_family_converge import Outlook

    house = House(tmp_path)
    there = Outlook(house.clock)
    house.sync.services["outlook"] = lambda _: there.service()
    a = house.sync.add_account("outlook", "", "Outlook")
    _, b = house.link()
    there.o.person_makes(
        subject="Meeting",
        isOrganizer=False,
        start={"dateTime": "2027-01-07T09:00:00", "timeZone": "UTC"},
        end={"dateTime": "2027-01-07T10:00:00", "timeZone": "UTC"},
    )

    def rounds() -> None:
        for _ in range(3):
            house.now += 90
            assert house.step(a).state == "ok" and house.step(b).state == "ok"

    rounds()
    (key,) = house.hub()
    house.store.apply("wall", [{"coll": "events", "key": key, "delete": True}])
    house.store.became(key, "other")
    rounds()
    with house.store.transaction() as db:
        db.execute("UPDATE sync_accounts SET token=NULL")  # everything is read again
    rounds()
    assert not house.hub() and not house.there()
    (event,) = there.o.live()
    event.data["isOrganizer"] = True
    there.o.person_edits(event.id, subject="Meeting, moved")
    event.data["isOrganizer"] = False  # news: now it does come back
    rounds()
    assert [s.title for s in house.hub().values()] == ["Meeting, moved"] and len(there.o.live()) == 1


def test_a_delete_that_got_no_answer_and_is_undone_here(house: House) -> None:
    """The service has deleted it because we asked: that is no reason to delete it here once more."""
    house.football()
    dav, a = house.link()
    house.same()
    dav.fault = lambda m, p: "after" if m == "DELETE" else None
    house.store.apply("wall", [{"coll": "events", "key": "e1", "delete": True}])
    house.step(a)
    dav.fault = lambda m, p: None
    assert not house.there()
    house.store.apply("wall", [{"coll": "events", "key": "e1", "set": {"title": "Football"}}])
    house.now += 7200
    assert [s.title for s in house.same()] == ["Football"]


def test_an_event_that_does_not_fit_is_deleted_there_and_put_back(tmp_path: Path) -> None:
    """The one that is back is the event it was, though the calendar cannot hold what that has become."""
    from test_family_converge import Outlook

    house = House(tmp_path)
    there = Outlook(house.clock)
    house.sync.services["outlook"] = lambda _: there.service()
    a = house.sync.add_account("outlook", "", "Outlook")
    dav, b = house.link()
    dav.put(ics("UID:same\nSUMMARY:Dinner\nDTSTART:20270107T090000Z\nDTEND:20270107T100000Z"))

    def rounds() -> None:
        for _ in range(3):
            house.now += 90
            assert house.step(b).state == "ok" and house.step(a).state == "ok"

    rounds()
    (key,) = house.hub()
    (event,) = there.o.live()
    event.props.clear()  # some program took our mark away
    there.o._touch(event)
    rounds()
    house.edit("events", key, rrule="FREQ=MONTHLY;INTERVAL=2;BYDAY=-1SU")
    rounds()
    assert "not up to date there" in house.sync.accounts()[0]["problem"]
    there.o.person_deletes(event.id)
    rounds()
    assert not there.o.live()
    event.calendar = "cal-main"
    there.o.events[event.id] = event
    there.o._touch(event)
    rounds()
    assert list(house.hub()) == [key] and len(house.there()) == 1


@pytest.mark.parametrize("ours", [False, True])
def test_the_first_one_is_put_back_after_we_made_it_again(house: House, ours: bool) -> None:
    """Deleted there and changed here, so it was made anew; then that is undone there. It is one event, with all that
    was said since."""
    dav, _ = house.link()
    if ours:
        house.football()
    else:
        dav.put(ics("UID:theirs\nSUMMARY:Dinner\nDTSTART:20270107T090000Z\nDTEND:20270107T100000Z"))
    house.same()
    (key,) = house.hub()
    ((href, (_, text)),) = dav.events().items()
    dav.remove(href)
    house.edit("events", key, notes="Bring cake")
    house.same()
    (again,) = dav.events()
    if again == href:
        return  # the same name: it can only be one
    dav.put(text, href)
    (one,) = house.same()
    assert list(house.hub()) == [key] and one.notes == "Bring cake"


def test_put_back_with_the_mark_of_the_event_it_was_copied_from(tmp_path: Path) -> None:
    from test_family_converge import Outlook

    from chairframe.family.outlook import KEY_PROP

    house = House(tmp_path)
    there = Outlook(house.clock)
    house.sync.services["outlook"] = lambda _: there.service()
    a = house.sync.add_account("outlook", "", "Outlook")

    def rounds(n: int = 3) -> None:
        for _ in range(n):
            house.now += 1000
            house.step(a)

    there.create(1, Series(title="Mine", start="2027-01-07T10:00", end="2027-01-07T11:00", tz=HOME))
    rounds()
    (key,), (event,) = house.hub(), there.o.live()
    there.o.person_deletes(event.id)
    rounds()
    event.props[KEY_PROP] = "phone.16"
    there.o.person_moves(event.id, "cal-main")
    rounds()
    assert list(house.hub()) == [key] and len(there.o.live()) == 1


def test_put_back_while_the_one_in_its_place_was_being_made(tmp_path: Path) -> None:
    """Deleted there and changed here; the one we made instead had no answer, and the first is put back."""
    from family_fakes.outlook_fake import Fault
    from test_family_converge import Outlook

    house = House(tmp_path)
    there = Outlook(house.clock)
    house.sync.services["outlook"] = lambda _: there.service()
    a = house.sync.add_account("outlook", "", "Outlook")

    def rounds() -> None:
        for _ in range(4):
            house.now += 1000
            house.step(a)

    house.football(rrule="")
    rounds()
    (first,) = there.o.live()
    there.o.person_deletes(first.id)
    house.edit("events", "e1", notes="Bring cake")
    there.o.faults = [Fault("timeout", True, method="POST", path="events") for _ in range(2)]
    house.now += 1000
    house.step(a)
    assert len(there.o.live()) == 1
    there.o.person_moves(first.id, "cal-main")
    rounds()
    assert list(house.hub()) == ["e1"] and house.hub()["e1"].notes == "Bring cake"
    assert len(there.o.live()) == 1


@pytest.mark.parametrize("service", ["google", "outlook"])
@pytest.mark.parametrize("fault", ["", "before", "after", "after, both"])
@pytest.mark.parametrize("here", ["edited", "deleted and put back", "deleted and put back later", "both"])
@pytest.mark.parametrize("between", [0, 1, 2, 3])
def test_put_back_there_while_it_is_made_again(
    tmp_path: Path, service: str, fault: str, here: str, between: int
) -> None:
    from test_family_converge import Google, Outlook

    house = House(tmp_path)
    there: Any = Google(house.clock) if service == "google" else Outlook(house.clock)
    house.sync.services[service] = lambda _: there.service()
    a = house.sync.add_account(service, "", service)

    def rounds(n: int) -> None:
        for _ in range(n):
            house.now += 1000
            house.step(a)

    house.football(rrule="")
    rounds(3)
    ((i, _),) = there.series().items()
    if service == "google":
        was = dict(there.g.person.cal.events[i])
        there.g.person.delete(i)
    else:
        there.o.person_deletes(i)
    if here in ("edited", "both"):
        house.edit("events", "e1", notes="Bring cake")
    if here != "edited":
        e = house.store.get("events", "e1")
        house.delete("events", "e1")
        if here == "deleted and put back later":
            rounds(1)
        house.edit("events", "e1", **{f: e[f] for f in ("title", "start", "end", "tz", "notes") if f in e})
    left = [2 if "both" in fault else 1]

    def lost(writes: bool) -> str | None:
        if writes and fault and left[0]:
            left[0] -= 1
            return fault.split(",")[0]
        return None

    there.fault = lost
    rounds(between)
    if service == "google":
        there.g._store(there.g.person.cal, was)
    else:
        there.o.person_moves(i, "cal-main")
    rounds(6)
    assert list(house.hub()) == ["e1"]
    assert house.hub()["e1"].notes == ("Bring cake" if here in ("edited", "both") else "")
    assert [canon(s, HOME) for s in there.series().values()] == list(house.hub().values())


NIGHT = "2027-10-31T02:"  # comes twice in Oslo


def test_the_second_of_two_times_goes_both_ways(house: House) -> None:
    dav, _ = house.link()
    house.football(start=NIGHT + "30", end=NIGHT + "50", tz="Europe/Oslo", second=["start", "end"], rrule="")
    house.same()
    (href,) = dav.events()
    text = dav.events()[href][1]
    assert "DTSTART:20271031T013000Z" in text and "DTEND:20271031T015000Z" in text
    assert house.store.get("events", "e1")["second"] == ["start", "end"]
    dav.put(text.replace("T013000Z", "T003000Z"), href)  # the first 02:30, to the second 02:50
    house.same()
    e = house.store.get("events", "e1")
    assert (e["start"], e["end"], e["second"], e["tz"]) == (NIGHT + "30", NIGHT + "50", ["end"], "Europe/Oslo")
    house.edit("events", "e1", start="2027-10-31T10:00", end="2027-10-31T11:00")
    house.same()
    assert "DTSTART;TZID=Europe/Oslo:20271031T100000" in dav.events()[href][1]


def test_a_program_that_forgets_the_zone_of_a_second_time_has_not_moved_the_event(house: House) -> None:
    dav, _ = house.link()
    house.football(start=NIGHT + "30", end="2027-10-31T03:00", tz="Europe/Oslo", second=["start"], rrule="")
    house.same()
    (href,) = dav.events()
    text = "\r\n".join(x for x in dav.events()[href][1].split("\r\n") if not x.startswith("X-CHAIRFRAME-TZ"))
    assert "DTSTART:20271031T013000Z" in text
    house.edit("events", "e1", start="2027-10-30T03:15", end="2027-10-30T04:15", second=[])
    house.now += 5
    stamp = datetime.fromtimestamp(house.now, UTC).strftime("%Y%m%dT%H%M%SZ")
    text = re.sub(r"(LAST-MODIFIED|DTSTAMP):\S+", rf"\1:{stamp}", text)
    dav.put(text.replace("SUMMARY:Football", "SUMMARY:Match"), href)
    house.same()
    e = house.store.get("events", "e1")
    assert (e["title"], e["start"], e["tz"]) == ("Match", "2027-10-30T03:15", "Europe/Oslo")


def test_a_date_of_a_series_is_the_second_of_two_times(house: House) -> None:
    dav, _ = house.link()
    house.football(start="2027-10-17T10:00", end="2027-10-17T11:00", tz="Europe/Oslo", rrule="FREQ=WEEKLY")
    own = {"start": NIGHT + "30", "end": NIGHT + "00", "second": ["end"]}
    house.edit("overrides", "e1@2027-10-31", **own)
    house.same()
    (href,) = dav.events()
    text = dav.events()[href][1]
    assert "DTEND:20271031T010000Z" in text
    dav.put(text.replace("DTEND:20271031T010000Z", "DTEND:20271031T011500Z"), href)
    house.same()
    got = house.sync.store.overrides("e1")["2027-10-31"]
    assert {f: got[f] for f in own} == {**own, "end": NIGHT + "15"}


@pytest.mark.parametrize("single", [False, True])
def test_a_skipped_time_stays_as_it_was_said(house: House, single: bool) -> None:
    dav, _ = house.link()
    said = {"start": "2027-03-28T02:30", "end": "2027-03-28T04:00"}
    if single:
        house.football(start="2027-03-21T10:00", end="2027-03-21T11:00", tz="Europe/Oslo", rrule="FREQ=WEEKLY")
        house.edit("overrides", "e1@2027-03-28", **said)
    else:
        house.football(tz="Europe/Oslo", rrule="", **said)

    def record() -> dict[str, Any]:
        got = house.sync.store.overrides("e1")["2027-03-28"] if single else house.store.get("events", "e1")
        return {f: got[f] for f in said}

    house.same()
    (href,) = dav.events()
    text = dav.events()[href][1]
    assert "20270328T033000" in text and "20270328T050000" in text and record() == said
    i = text.rindex("SUMMARY")
    dav.put(text[:i] + "SUMMARY:Changed there" + text[text.index("\r\n", i) :], href)
    house.same()
    assert record() == said
    dav.put(dav.events()[href][1].replace("20270328T050000", "20270328T060000"), href)
    house.same()
    assert record() == {"start": "2027-03-28T03:30", "end": "2027-03-28T06:00"}


def test_an_event_that_always_changes_as_it_is_written_is_set_aside(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    from chairframe.family.model import Changed

    house.football()
    _, a = house.link()
    house.same()
    service = house.sync._made[a]
    real = service.update

    def never(remote: Any, series: Any) -> Any:
        raise Changed("again")

    monkeypatch.setattr(service, "update", never)
    house.edit("events", "e1", title="Ours")
    for _ in range(5):
        house.now += 90
        assert house.step(a).state == "ok"
    account = house.sync.accounts()[0]
    assert (account["code"], account["code_args"]) == ("events", {"n": 1})
    assert "keeps changing" in account["problem"]
    monkeypatch.setattr(service, "update", real)
    house.now += 7 * 3600
    assert [s.title for s in house.same()] == ["Ours"]
    account = house.sync.accounts()[0]
    assert (account["code"], account["problem"]) == ("", "")


def test_a_problem_has_a_code_for_other_languages(house: House) -> None:
    for i in range(24):
        house.football(f"e{i}")
    dav, a = house.link()
    house.same()
    said = lambda: [house.sync.accounts()[0][n] for n in ("state", "code", "code_args")]  # noqa: E731
    assert said() == ["ok", "", {}]
    dav.fault = lambda m, p: "before"
    house.step(a)
    assert said() == ["away", "away", {}]
    dav.fault = lambda m, p: None
    for i in range(20):
        house.store.apply("wall", [{"coll": "events", "key": f"e{i}", "delete": True}])
    house.now += 7200
    house.step(a)
    assert said() == ["check", "deleted_here", {"n": 20, "of": 24}]
    house.sync._set_account(a, state="check", problem="An older copy was put back.")  # as backup.py does
    assert said() == ["check", "check", {}]


def test_the_old_event_put_back_there_is_one_of_its_own(house: House) -> None:
    house.football(rrule="FREQ=WEEKLY")
    dav, _ = house.link()
    house.same()
    old, (_, text) = next(iter(dav.events().items()))
    house.store.apply("wall", [{"coll": "events", "key": "e1", "split": "2027-01-05", "to": "e9", "set": {}}])
    house.same()
    dav.put(text.replace("Football", "Old"), old)
    assert [s.title for s in house.same()] == ["Football", "Old"]


@pytest.mark.parametrize("where", ["_bring", "_both", "_landed", "_key_for", "_send"])
def test_a_fault_with_one_event_does_not_stop_the_others(
    house: House, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    from chairframe.family import sync

    house.football("bad", title="bad")  # the marks are looked for by title: "bad" may be part of a random key
    dav, a = house.link()
    house.same()
    real = getattr(sync._Run, where)

    def faulty(run: Any, *args: Any, **kw: Any) -> Any:
        if "='bad" in repr(args) or "': 'bad" in repr(args):
            raise AssertionError("a bug")
        return real(run, *args, **kw)

    with monkeypatch.context() as m:
        m.setattr(sync._Run, where, faulty)
        dav.edit(next(iter(dav.events())), set_(title="bad 2"))
        dav.put(ics("UID:bad-3\nSUMMARY:bad 3\nDTSTART:20270107T090000Z"))
        house.edit("events", "bad", location="Hall")
        house.football("good", title="good")
        dav.put(ics("UID:u1\nSUMMARY:fine\nDTSTART:20270107T090000Z"))
        for _ in range(3):
            assert house.step(a).state == "ok"
        titles = {s.title for s in house.hub().values()}
        assert {"good", "fine"} <= titles and {"good", "fine"} <= {s.title for s in house.there()}
        if where != "_landed":  # that one had arrived, and is found right when it is read again
            assert "Something went wrong with it here" in house.sync.accounts()[0]["problem"]
    house.now += 7 * 3600  # with the fault mended nothing was lost
    assert sorted(s.title for s in house.same()) == ["bad 2", "bad 3", "fine", "good"]
    assert {s.location for s in house.there() if s.title == "bad 2"} == {"Hall"}
    assert house.sync.accounts()[0]["problem"] == ""


def test_an_event_that_cannot_be_asked_for_does_not_stop_the_others(house: House) -> None:
    house.football("bad", title="bad")
    house.football("other", title="other")
    dav, a = house.link()
    house.same()
    bad = next(h for h, (_, text) in dav.events().items() if "SUMMARY:bad" in text)
    service = house.sync._service(house.sync.account(a))
    real, asked = service.get, []

    def get(remote_id: str) -> Any:
        if remote_id == bad:
            asked.append(1)
            raise ValueError("a bug")
        return real(remote_id)

    service.get = get  # type: ignore[method-assign]
    dav.remove(bad)
    house.football("good", title="good")
    for _ in range(3):
        assert house.step(a).state == "ok"
    assert asked and "good" in {s.title for s in house.there()}
    assert "1 event is" in house.sync.accounts()[0]["problem"]
    service.get = real  # type: ignore[method-assign]
    house.now += 7 * 3600
    assert [s.title for s in house.same()] == ["good", "other"]
    assert house.sync.accounts()[0]["problem"] == ""


def test_a_copy_made_in_outlook_as_the_first_one_goes_is_an_event_of_its_own(tmp_path: Path) -> None:
    """It carries our key along. The first one, put back in another calendar, must not become the copy or replace it."""
    from test_family_converge import Outlook

    house = House(tmp_path)
    dav, _ = house.link()
    href_ = dav.put(ics("UID:u1\nSUMMARY:First\nDTSTART:20270107T090000Z"))
    text = dav.events()[href_][1]
    there = Outlook(house.clock)
    house.sync.services["outlook"] = lambda _: there.service()
    house.sync.add_account("outlook", "", "Outlook")

    def settle() -> list[str]:
        for _ in range(6):
            house.now += 90
            for account in house.sync.accounts():
                assert house.step(account["key"]).state == "ok"
        return sorted(s.title for s in house.hub().values())

    assert settle() == ["First"]
    (first,) = there.o.live()
    copied = there.o.person_copies(first.id)
    there.o.person_edits(copied.id, subject="Second")
    there.o.person_deletes(first.id)
    dav.remove(href_)
    assert settle() == ["Second"]
    dav.put(text, href_)
    assert settle() == ["First", "Second"]
    assert (
        sorted(s.title for s in dav.series().values()) == sorted(s.title for s in there.series().values()) == settle()
    )


def test_an_event_the_store_cannot_keep_is_counted(house: House) -> None:
    dav, _ = house.link()
    h = dav.put(ics("UID:u1\nSUMMARY:Very long\nDTSTART;VALUE=DATE:20270107\nDTEND;VALUE=DATE:20470107"))
    dav.put(ics("UID:u2\nSUMMARY:fine\nDTSTART:20270107T090000Z"))
    key = house.sync.accounts()[0]["key"]
    for _ in range(3):
        house.step(key)
    assert [s.title for s in house.hub().values()] == ["fine"]
    assert "1 event is" in house.sync.accounts()[0]["problem"]
    dav.remove(h)
    house.one()
    assert house.sync.accounts()[0]["problem"] == ""


@pytest.mark.parametrize("side", ["here", "there"])
def test_another_first_date_all_day_and_other_zones(house: House, side: str) -> None:
    house.football(rrule="FREQ=WEEKLY;UNTIL=20270401T215959Z")
    house.edit("overrides", "e1@2027-01-12", title="Cup")
    dav, _ = house.link()
    house.same()
    for start, end, tz in (
        ("2027-01-06T17:00", "2027-01-06T18:00", HOME),
        ("2027-01-06", "2027-01-08", ""),
        ("2027-01-06T23:30", "2027-01-07T00:30", "America/New_York"),
        ("2027-03-24T02:30", "2027-03-24T03:30", HOME),  # on the 28th there is no such time
    ):
        if side == "here":
            house.edit("events", "e1", start=start, end=end, all_day=not tz, tz=tz)
        else:
            dav.edit(href(dav), set_(start=start, end=end, all_day=not tz, tz=tz))
        s = house.one()
        assert (s.start, s.end, s.tz) == (start, end, tz)


# -- several calendars -------------------------------------------------------------------------------------------------


def test_the_same_invitation_in_two_calendars_is_one_event(house: House) -> None:
    a_dav, _ = house.link("a", person="p1")
    b_dav, _ = house.link("b", person="p2")
    text = ics("UID:inv@school\nSUMMARY:Parents' evening\nDTSTART:20270107T170000Z")
    a_dav.put(text)
    b_dav.put(text)
    house.one()
    (event,) = house.store.all("events").values()
    assert event["people"] == ["p1", "p2"]
    a_dav.edit(href(a_dav), set_(title="Moved"))
    assert house.one().title == "Moved"


def test_an_invitation_that_comes_after_our_copy(house: House) -> None:
    house.link("a")
    b_dav, _ = house.link("b")
    text = ics("UID:inv@school\nSUMMARY:Parents' evening\nDTSTART:20270107T170000Z")
    house.davs["a"].put(text)
    house.same()
    b_dav.put(text)
    house.one()
    assert ical.read(b_dav.events()[href(b_dav)][1]).uid == "inv@school"  # the real one stayed


def test_an_invitation_that_comes_while_our_copy_is_on_its_way(tmp_path: Path) -> None:
    """The answer to our copy is lost, and the invitation itself comes before the copy in the list."""
    from test_family_converge import Outlook

    from chairframe.family.model import ServiceDown

    house = House(tmp_path)
    there = Outlook(house.clock)
    first: list[str] = []

    class Slow:
        def __init__(self) -> None:
            self.real = there.service()

        def __getattr__(self, name: str) -> Any:
            return getattr(self.real, name)

        def create(self, key: str, series: Series) -> Any:
            self.real.create(key, series)
            raise ServiceDown("no answer")

        def changes(self, token: str | None) -> Any:
            got = self.real.changes(token)
            got.items.sort(key=lambda r: r.remote_id not in first)
            return got

    dav, a = house.link()
    house.sync.services["outlook"] = lambda _: Slow()
    b = house.sync.add_account("outlook", "", "Outlook")
    house.step(b)
    dav.put(ics("UID:inv@school\nSUMMARY:Parents' evening\nDTSTART:20270107T170000Z\nDTEND:20270107T180000Z"))
    house.step(a)
    house.step(b)
    assert len(there.o.live()) == 1
    when = {k: {"dateTime": f"2027-01-07T{h}:00:00", "timeZone": "UTC"} for k, h in (("start", 17), ("end", 18))}
    theirs = there.o.person_makes(subject="Parents' evening", isOrganizer=False, **when)
    head = bytes.fromhex("040000008200E00074C5B7101A82E008") + bytes(24)
    theirs.uid = (head + b"vCal-Uid\x01\x00\x00\x00inv@school\x00").hex().upper()
    first.append(theirs.id)
    for _ in range(4):
        house.now += 1000
        house.step(b)
        house.step(a)
    assert len(house.hub()) == 1
    assert [e.id for e in there.o.live()] == [theirs.id]


def test_moved_from_one_calendar_to_the_other(house: House) -> None:
    a_dav, a = house.link("a", mirror=False)
    b_dav, b = house.link("b", mirror=False)
    text = ics("UID:u1\nSUMMARY:Swim\nDTSTART:20270107T170000Z")
    for src, dst, order in ((a_dav, b_dav, (a, b)), (b_dav, a_dav, (a, b))):
        src.put(text) if not src.events() else None
        house.settle()
        src.remove(href(src))
        dst.put(text)
        for k in order:
            house.step(k)
        house.settle()
        assert (len(house.hub()), len(src.events()), len(dst.events())) == (1, 0, 1)


def test_a_calendar_that_only_shares_its_own(house: House) -> None:
    house.football()
    dav, _ = house.link(mirror=False)
    h = dav.put(ics("UID:work\nSUMMARY:Meeting\nDTSTART:20270107T170000Z"))
    house.settle()
    assert list(dav.events()) == [h] and len(house.hub()) == 2
    key = next(k for k in house.hub() if k != "e1")
    house.edit("events", key, title="Long meeting")
    house.settle()
    assert dav.series()[h].title == "Long meeting"
    house.delete("events", key)
    house.settle()
    assert not dav.events() and set(house.hub()) == {"e1"}


# -- a service that writes things its own way --------------------------------------------------------------------------


def test_other_ways_to_write_the_same_are_no_changes(house: House) -> None:
    def rewrite(c: ical.Component) -> None:
        for e in c.children:
            if e.name == "VEVENT":
                if d := e.get("DESCRIPTION"):
                    d.value += " \\n"
                if r := e.get("RRULE"):
                    r.value = ";".join(reversed(r.value.split(";"))) + ";INTERVAL=1;WKST=SU;BYDAY=TU"

    dav, _ = house.link()
    dav.rewrite = rewrite
    house.football(notes="Shoes", title=" Football ")
    house.one()
    assert dav.writes == 1
    house.edit("events", "e1", notes="Shoes and water")
    house.one()
    assert dav.writes == 2


def test_two_services_that_disagree_about_letters_leave_each_other_alone(house: House) -> None:
    def make(f: Callable[[str], str]) -> Callable[[ical.Component], None]:
        def rewrite(c: ical.Component) -> None:
            for e in c.children:
                if t := e.get("SUMMARY"):
                    t.value = f(t.value)

        return rewrite

    house.link("a")[0].rewrite = make(str.upper)
    house.link("b")[0].rewrite = make(str.lower)
    house.football()
    house.settle(8)
    house.edit("events", "e1", title="Handball")
    house.settle(8)
    assert {house.there("a")[0].title, house.there("b")[0].title} == {"HANDBALL", "handball"}


def test_what_a_service_cannot_hold_stays_here(house: House) -> None:
    dav, a = house.link()
    house.football()
    house.same()
    service = house.sync._service(house.sync.account(a))
    service.fits = lambda s: "It has no form for this repetition." if "BYSETPOS" in s.rrule else None
    odd = "FREQ=MONTHLY;BYDAY=TU;BYSETPOS=2"
    house.edit("events", "e1", rrule=odd, title="Match")
    house.football("e2", rrule=odd)
    house.settle()
    assert house.sync.accounts()[0]["problem"].startswith("2 events are not up to date there. It has no form")
    assert house.there()[0].title == "Football" and house.hub()["e1"].title == "Match"
    dav.edit(href(dav), set_(location="Hall"))  # what they change still comes in
    house.settle()
    assert house.hub()["e1"].location == "Hall"
    house.edit("events", "e1", rrule="FREQ=WEEKLY")
    house.delete("events", "e2")
    assert house.one().title == "Match"
    assert house.sync.accounts()[0]["problem"] == ""


def test_people_only_in_the_store(house: House) -> None:
    house.football()
    dav, _ = house.link()
    house.same()
    writes = dav.writes
    house.edit("events", "e1", people=["p1"])
    house.edit("items", "i1", list="l", text="Milk")
    house.settle()
    assert dav.writes == writes


# -- trouble -----------------------------------------------------------------------------------------------------------


def test_away_backs_off_and_comes_back(house: House) -> None:
    dav, a = house.link()
    house.football()
    dav.fault = lambda m, p: "500"
    waits = []
    for _ in range(12):
        assert house.step(a).state == "away"
        waits.append(house.sync.account(a).next_at - house.now)
    assert 15 <= waits[0] <= 30 and 1800 <= waits[-1] <= 3600
    dav.fault = lambda m, p: "429"
    house.step(a)
    dav.fault = lambda m, p: None
    house.one()
    assert house.sync.accounts()[0]["problem"] == "" and house.sync.account(a).tries == 0


@pytest.mark.parametrize("ask", [None, 3000.0])
def test_asked_to_wait_it_waits_longer(house: House, ask: float | None) -> None:
    from chairframe.family.model import ServiceDown

    _, a = house.link()

    class Busy:
        server_clock = ServerClock(house.clock)

        def changes(self, token: str | None) -> Any:
            raise ServiceDown("Slow down", 60.0 if ask is None else ask)

    house.sync.services["fake"] = lambda _: Busy()  # type: ignore[assignment,return-value]
    house.sync.forget_service(a)
    waits = []
    for _ in range(8):
        assert house.step(a).state == "away"
        waits.append(house.sync.account(a).next_at - house.now)
    assert waits[0] >= (ask or 150) and 3600 <= waits[-1] <= 7200


@pytest.mark.parametrize("service", ["google", "outlook", "caldav", "apple"])
def test_how_often_it_asks(house: House, service: str) -> None:
    from chairframe.family.sync import POLL_SECONDS

    _, a = house.link()
    house.sync.services[service] = house.sync.services["fake"]
    house.sync._set_account(a, service=service)
    waits = []
    for _ in range(60):
        house.now += 7.3
        assert house.step(a).state == "ok"
        at = house.sync.account(a).next_at
        waits.append(at - house.now)
        assert 2 <= at % 60 <= 58 or POLL_SECONDS[1] - POLL_SECONDS[0] < 4
    assert POLL_SECONDS[0] <= min(waits) and max(waits) <= POLL_SECONDS[1]
    assert max(waits) - min(waits) > (POLL_SECONDS[1] - POLL_SECONDS[0]) / 3


def test_the_settings_page_asks_once_when_it_is_opened(house: House) -> None:
    _, a = house.link()
    house.same()

    def due() -> bool:
        return house.sync.account(a).next_at == 0

    house.sync.opened()
    assert due()
    house.step(a)
    for _ in range(100):  # a page left open that keeps asking
        house.now += 5
        house.sync.opened()
        assert not due()
    house.now += 61
    house.sync.opened()
    assert due()


def test_one_event_the_service_chokes_on_does_not_stop_the_others(house: House) -> None:
    dav, a = house.link()
    for k in ("bad", "e1", "e2"):
        house.football(k, title=k)
    dav.fault = lambda m, p: "500" if m == "PUT" and "bad" in p else None
    for _ in range(8):
        house.step(a)
    assert sorted(s.title for s in house.there()) == ["e1", "e2"]
    assert "1 event is not up to date" in house.sync.accounts()[0]["problem"]
    writes = len(dav.requests)
    house.step(a)
    assert "PUT" not in [m for m, _ in dav.requests[writes:]]  # not over and over
    dav.fault = lambda m, p: None
    house.edit("events", "bad", title="good")
    assert len(house.same()) == 3 and house.sync.accounts()[0]["problem"] == ""


def test_a_new_password(house: House) -> None:
    dav, a = house.link()
    dav.password = "new"
    assert house.step(a).state == "login"
    assert house.sync.accounts()[0]["state"] == "login"
    dav.password = "abcd-efgh-ijkl-mnop"
    house.sync.logged_in("")
    house.same()


@pytest.mark.parametrize("side", ["here", "there"])
@pytest.mark.parametrize("answer", ["accept", "restore"])
def test_most_events_deleted_at_once_asks_first(house: House, side: str, answer: str) -> None:
    dav, a = house.link()
    for i in range(30):
        house.football(f"e{i}", title=str(i))
    house.same()
    if side == "there":
        for h in list(dav.events())[:20]:
            dav.remove(h)
    else:
        for i in range(20):
            house.delete("events", f"e{i}")
    writes = dav.writes
    for _ in range(3):
        assert house.step(a).state == "check"
    assert "20 of 30" in house.sync.accounts()[0]["problem"]
    assert (dav.writes, len(house.hub())) == (writes, 30 if side == "there" else 10)
    house.sync.answer(a, answer)
    assert len(house.same()) == (10 if answer == "accept" else 30)


def test_an_empty_calendar_after_a_lost_token_asks_first(house: House) -> None:
    dav, a = house.link()
    for i in range(30):
        house.football(f"e{i}")
    house.same()
    for events in dav.calendars.values():
        events.clear()
    dav.expire()
    assert house.step(a).state == "check" and len(house.hub()) == 30


def test_unlinking_leaves_the_events(house: House) -> None:
    dav, a = house.link()
    house.football()
    dav.put(ics("UID:u1\nSUMMARY:Dentist\nDTSTART:20270107T090000Z"))
    house.same()
    house.sync.remove_account(a)
    assert (len(house.hub()), len(dav.events()), house.sync.accounts()) == (2, 2, [])
    house.sync.add_account("fake", "a", "A")
    assert len(house.same()) == 2  # linked again: found again, not doubled


def test_two_houses_on_one_calendar(tmp_path: Path) -> None:
    """Grandparents with a wall of their own, on the same shared calendar."""
    one, two = House(tmp_path / "1"), House(tmp_path / "2")
    dav, _ = one.link()
    two.davs["a"] = dav
    two.sync.add_account("fake", "a", "A")
    one.football()
    for _ in range(3):
        one.same()
        two.same()
    two.edit("events", "e1", title="Match")
    two.settle()
    assert one.one().title == "Match" and two.one().title == "Match"


def test_by_itself(house: House) -> None:
    house.sync.clock = time.time
    house.store._clock = time.time
    dav, _a = house.link()
    house.sync.start()
    try:
        house.football()
        for _ in range(100):
            if dav.events():
                break
            time.sleep(0.05)
        assert [s.title for s in house.there()] == ["Football"]
    finally:
        house.sync.stop()


def test_no_secret_in_what_the_pages_get(house: House) -> None:
    house.link()
    assert "login" not in json.dumps(house.sync.accounts()[0])


def test_an_edit_of_an_event_deleted_on_the_date_of_an_old_split_goes_to_no_other(house: House) -> None:
    house.football(rrule="FREQ=WEEKLY")
    op = {"coll": "events", "key": "e1", "split": "2027-01-19", "to": "e2", "set": {"title": "Later", "notes": "Shoes"}}
    assert "error" not in house.store.apply("wall", [op])[0]
    dav, a = house.link()
    house.same()
    house.edit("events", "e1", start="2027-01-19T17:00", end="2027-01-19T18:00", rrule="")
    house.same()
    (there,) = (h for h, s in dav.series().items() if s.title == "Football")
    dav.edit(there, set_(notes="Cake"))
    house.delete("events", "e1")
    house.step(a)
    assert sorted((s.title, s.notes) for s in house.same()) == [("Football", "Cake"), ("Later", "Shoes")]


def test_a_file_made_again_and_deleted_again(house: House) -> None:
    """Made again under the same name in the step that had listed the old one: the new one is not in that list."""
    house.football()
    dav, a = house.link(sync=False)
    house.step(a)
    dav.remove(href(dav))
    house.edit("events", "e1", title="Supper")
    house.step(a)
    dav.remove(href(dav))
    assert house.same() == []


def test_the_dates_of_a_create_whose_version_nobody_could_read(house: House) -> None:
    """iCloud says that it has made it, and nothing after that. It is known to be ours: deleted here, it goes."""
    dav, a = house.link()
    house.football()
    dav.fault = lambda m, p: "before" if m != "PUT" and dav.events() else None
    house.step(a)
    dav.fault = lambda m, p: None
    house.delete("events", "e1")
    house.now += 7200
    assert house.same() == [] and not dav.events()


def outlook(house: House) -> tuple[Any, str]:
    from test_family_converge import Outlook

    there = Outlook(house.clock)
    house.sync.services["outlook"] = lambda _: there.service()
    return there, house.sync.add_account("outlook", "", "Outlook")


def test_the_first_is_put_back_while_ours_is_made_again(house: House) -> None:
    """Two in Outlook, both ours, and the program stops before it hears of the second. No person has copied it."""
    house.football(rrule="")
    there, a = outlook(house)
    _, b = house.link()

    def rounds() -> None:
        for _ in range(4):
            house.now += 90
            assert house.step(a).state == "ok" and house.step(b).state == "ok"

    rounds()
    (first,) = there.o.live()
    there.o.person_deletes(first.id)
    house.edit("events", "e1", title="Supper")
    real = house.sync.services["outlook"]

    posts: list[int] = []

    def back(method: str, path: str) -> None:
        posts.append(1) if method == "POST" and path.endswith("/events") else None
        if len(posts) == 2:  # to the first one Outlook answers with the event that is deleted
            first.calendar = "cal-main"

    back.again = True  # type: ignore[attr-defined]

    class Dies:
        def __init__(self) -> None:
            self.__dict__["real"] = real(None)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.real, name)

        def create(self, key: str, series: Series) -> Any:
            there.o.before = back
            self.real.create(key, series)
            raise KeyboardInterrupt

    house.sync.services["outlook"] = lambda _: Dies()
    house.sync.forget_service(a)
    with pytest.raises(KeyboardInterrupt):
        house.step(a)
    assert len(there.o.live()) == 2
    there.o.before = None
    house.restart()
    house.sync.services["outlook"] = real
    there.o.person_edits(first.id, showAs="free")
    rounds()
    assert [s.title for s in house.hub().values()] == ["Supper"] == [s.title for s in there.series().values()]
    assert [s.title for s in house.there()] == ["Supper"]


@pytest.mark.parametrize("known", [True, False])
def test_a_copy_of_a_copy_does_not_become_the_event_that_was_deleted(house: House, known: bool) -> None:
    """`known`: the first copy was read before the first event went."""
    house.football(rrule="")
    there, a = outlook(house)
    _, b = house.link()

    def rounds() -> None:
        for _ in range(4):
            house.now += 90
            assert house.step(a).state == "ok" and house.step(b).state == "ok"

    rounds()
    (first,) = there.o.live()
    copied = there.o.person_copies(first.id)
    there.o.person_edits(copied.id, subject="Copy")
    if known:
        rounds()
    there.o.person_deletes(first.id)
    house.edit("events", "e1", rrule="FREQ=MONTHLY;BYMONTHDAY=4,5")  # Outlook cannot hold it: it stays away there
    rounds()
    house.now += 60
    again = there.o.person_copies(copied.id)
    there.o.person_edits(again.id, subject="Copy of the copy")
    rounds()
    names = ["Copy", "Copy of the copy", "Football"]
    assert sorted(s.title for s in house.hub().values()) == names == sorted(s.title for s in house.there())
    assert sorted(s.title for s in there.series().values()) == names[:2]


def test_a_copy_is_still_a_copy_when_the_calendar_is_linked_anew(house: House) -> None:
    house.football(rrule="")
    there, a = outlook(house)

    def rounds() -> None:
        for _ in range(3):
            house.now += 90
            assert house.step(a).state == "ok"

    rounds()
    (first,) = there.o.live()
    copied = there.o.person_copies(first.id)
    there.o.person_edits(copied.id, subject="Copy")
    rounds()
    house.sync.remove_account(a)
    there.o.person_deletes(first.id)
    a = house.sync.add_account("outlook", "", "Outlook")
    rounds()
    assert sorted(s.title for s in house.hub().values()) == ["Copy", "Football"]
    assert sorted(s.title for s in there.series().values()) == ["Copy", "Football"]


def test_the_end_said_another_way_does_not_hold_for_a_series_that_moved(house: House) -> None:
    """The wall moves "2 times" to another day; a calendar writes "until the 8th", which is the same two dates there."""
    base = Series(title="x", start="2027-05-01T03:00", end="2027-05-01T04:00", tz=HOME, rrule="FREQ=WEEKLY;COUNT=2")
    moved = replace(base, start="2027-05-02T07:30", end="2027-05-02T08:00")
    for end, kept in (("20270508", True), ("20270514", True), ("20270515", False), ("20270502", False)):
        rule = f"FREQ=WEEKLY;UNTIL={end}"
        said, was = canon(replace(base, rrule=rule), HOME), canon(base, HOME)
        assert said and was
        for hub, there in ((moved, said), (said, moved)):
            for now, updated in ((1.0, 2.0), (2.0, 1.0)):
                # What is as it was here was not said here either
                at = lambda f, _, now=now, hub=hub, was=was: now if units(hub).get(f) != units(was).get(f) else 0.0  # noqa: E731
                got = merge(hub, there, units(was), units(was), at, lambda _, updated=updated: updated)
                assert got["when"] == units(moved)["when"]
                assert got["rrule"] == (base.rrule if kept else rule)


@pytest.mark.parametrize("swapped", [False, True])
def test_a_series_is_all_day_now_and_its_date_has_a_time_on_both_sides(swapped: bool) -> None:
    base = Series(title="x", start="2027-05-01T03:00", end="2027-05-01T04:00", tz=HOME, rrule="FREQ=WEEKLY")
    timed = {"start": "2027-05-08T12:00", "end": "2027-05-08T13:00"}
    whole = replace(base, start="2027-05-01", end="2027-05-02", tz="", all_day=True)
    theirs = replace(whole, overrides={"2027-05-08": {"start": "2027-05-08T03:00", "end": "2027-05-08T04:00"}})
    ours = replace(base, overrides={"2027-05-08": timed})
    hub, there = (theirs, ours) if swapped else (ours, theirs)
    got = merge(hub, there, units(base), units(base), lambda *_: 1.0, lambda _: 2.0, home=HOME)
    assert got["when"] == units(whole)["when"]
    assert got["o:2027-05-08"]["start"] in ("2027-05-08T12:00", "2027-05-08T03:00")
