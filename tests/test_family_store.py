import copy
import json
import random
import sqlite3
import threading
import time
from datetime import date, timedelta

import pytest

from chairframe.family import recur
from chairframe.family.store import Store
from chairframe.family.view import View

OSLO = "Europe/Oslo"


@pytest.fixture
def make(tmp_path):
    made = []

    def f(name="a", **more):
        s = Store(tmp_path / name / "family.sqlite3", durable=False, **more)
        made.append(s)
        return s

    yield f
    for s in made:
        s.close()


@pytest.fixture
def store(make):
    s = make()
    do(s, "settings", "family", set={"tz": OSLO})
    return s


def do(s, coll, key, client="wall", tz=None, **op):
    return s.apply(client, [{"coll": coll, "key": key} | op], tz=tz)[0]


def ok(s, *args, **op):
    answer = do(s, *args, **op)
    assert "error" not in answer, answer
    return answer["rev"]


def dates(s, key, first="2026-01-01", last="2028-01-01"):
    d = recur.date.fromisoformat
    return [x.isoformat() for x in recur.dates(s.get("events", key), d(first), d(last))]


def weekly(s, key="e", **more):
    """Tuesdays from 2026-12-01, 17:00 to 18:30."""
    fields = {
        "title": "Football",
        "start": "2026-12-01T17:00",
        "end": "2026-12-01T18:30",
        "rrule": "FREQ=WEEKLY;BYDAY=TU",
    }
    return ok(s, "events", key, set=fields | more)


# ---- records ----


def test_fields_merge_and_the_last_one_wins(store):
    base = ok(store, "events", "e", set={"title": "A", "start": "2026-12-28T10:00"})
    ok(store, "events", "e", client="wall", set={"title": "B"}, base=base)
    ok(store, "events", "e", client="phone", set={"location": "Hall", "title": "C"}, base=base)
    e = store.get("events", "e")
    assert (e["title"], e["location"], e["end"], e["tz"]) == ("C", "Hall", "2026-12-28T11:00", OSLO)
    assert store.changes_since(base) == [("events", "e")]


def test_times_are_kept_for_each_field(store):
    ok(store, "events", "e", set={"title": "A", "start": "2026-12-28T10:00"})
    store.apply("sync:a", [{"coll": "events", "key": "e", "set": {"title": "B", "start": "2026-12-28T10:00"}}], now=5.0)
    t = store.field_times("events", "e")
    assert t["title"] == 5.0 and t["start"] > 5.0
    rev = store.rev
    ok(store, "events", "e", set={"title": "B"})  # nothing new
    assert store.rev == rev


def test_an_edit_beats_a_delete_that_did_not_know_of_it(store):
    base = weekly(store)
    ok(store, "events", "e", client="phone", set={"title": "Cup"}, base=base)
    assert do(store, "events", "e", delete=True, base=base)["kept"]
    assert store.get("events", "e")["title"] == "Cup"
    ok(store, "events", "e", delete=True, base=store.rev)
    assert store.get("events", "e") is None
    ok(store, "events", "e", client="phone", set={"notes": "x"}, base=base)
    assert store.get("events", "e")["title"] == "Cup"


def test_one_knows_ones_own_edits(store):
    """An outbox sent in one go has the same base throughout."""
    base = weekly(store)
    ok(store, "events", "e", client="phone", set={"title": "Cup"}, base=base)
    ok(store, "events", "e", client="phone", delete=True, base=base)
    assert store.get("events", "e") is None


def test_undoing_a_delete_brings_everything_back(store):
    weekly(store)
    ok(store, "overrides", "e@2026-12-08", set={"title": "Cup"})
    ok(store, "overrides", "e@2026-12-15", set={"title": "Away"})
    ok(store, "overrides", "e@2026-12-15", delete=True)
    ok(store, "events", "e", delete=True, base=store.rev)
    assert store.overrides("e") == {}
    ok(store, "events", "e", set={"title": "Football"}, base=store.rev)
    assert store.overrides("e") == {"2026-12-08": {"title": "Cup"}}
    ok(store, "lists", "l", set={"title": "Groceries"})
    for i in "ab":
        ok(store, "items", i, set={"list": "l", "text": i})
    ok(store, "items", "a", delete=True)
    ok(store, "lists", "l", delete=True)
    assert not store.all("items")
    ok(store, "lists", "l", set={"title": "Groceries"})
    assert list(store.all("items")) == ["b"]
    for coll, fields in (("people", {"name": "Ida", "color": "#d6336c"}), ("chores", {"title": "Cat", "stars": 2})):
        ok(store, coll, "x", set=fields)
        ok(store, coll, "x", delete=True)
        ok(store, coll, "x", set=dict(list(fields.items())[:1]))
        assert store.get(coll, "x") == fields


def test_an_edit_of_one_date_or_item_keeps_the_whole(store):
    base = weekly(store)
    ok(store, "overrides", "e@2026-12-08", client="phone", set={"title": "Cup"}, base=base)
    assert do(store, "events", "e", delete=True, base=base)["kept"]
    ok(store, "events", "e", delete=True, base=store.rev)
    ok(store, "overrides", "e@2026-12-15", client="phone", set={"title": "Final"}, base=base)
    assert set(store.overrides("e")) == {"2026-12-08", "2026-12-15"} and store.get("events", "e")
    ok(store, "events", "e", delete=True)
    ok(store, "overrides", "e@2026-12-22", client="phone", set={"cancelled": True}, base=base)
    assert store.get("events", "e") is None  # taking a date away is no reason to bring it back


def test_a_date_taken_away_against_a_date_changed(store):
    base = weekly(store)
    key = "e@2026-12-08"
    ok(store, "overrides", key, client="phone", set={"title": "Cup"}, base=base)
    assert do(store, "overrides", key, set={"cancelled": True}, base=base)["kept"]
    ok(store, "overrides", key, set={"cancelled": True}, base=store.rev)
    assert store.get("overrides", key)["cancelled"] is True
    ok(store, "overrides", key, client="phone", set={"title": "Final"}, base=base)
    assert store.get("overrides", key) == {"title": "Final"}


def test_what_is_known_by_a_date_begins_afresh(store):
    ok(store, "meals", "2026-12-28", set={"title": "Soup", "notes": "salt", "shopping": ["Leeks"]})
    ok(store, "meals", "2026-12-28", delete=True, base=store.rev)
    ok(store, "meals", "2026-12-28", client="phone", set={"title": "Pizza"}, base=store.rev)
    assert store.get("meals", "2026-12-28") == {"title": "Pizza"}


def test_a_chore_done_takes_what_it_was_worth(store):
    ok(store, "chores", "c", set={"title": "Cat", "stars": 3, "person": "p"})
    ok(store, "done", "c@2026-12-28", set={})
    done = store.get("done", "c@2026-12-28")
    assert (done["stars"], done["person"]) == (3, "p") and done["at"] > 0


@pytest.mark.parametrize(
    ("coll", "key", "fields"),
    [
        ("nothing", "a", {}),
        ("events", "a b", {"title": "x"}),
        ("events", "a", {"title": "no start"}),
        ("events", "a", {"start": "2026-02-30"}),
        ("events", "a", {"start": "2026-02-20T25:00"}),
        ("events", "a", {"start": "9999-12-31"}),
        ("events", "a", {"start": "2026-02-20T10:00", "end": "2026-02-20T09:00"}),
        ("events", "a", {"start": "2026-02-20", "end": "2226-02-20"}),
        ("events", "a", {"start": "2026-02-20", "rrule": "FREQ=HOURLY"}),
        ("events", "a", {"start": "2026-02-20T10:00", "tz": "../etc/passwd"}),
        ("events", "a", {"start": "2026-02-20", "title": 5}),
        ("events", "a", {"start": "2026-02-20", "title": "\ud800"}),
        ("events", "a", {"start": "2026-02-20", "people": [None]}),
        ("events", "a", {"start": "2026-02-20", "all_day": 1}),
        ("events", "a", {"start": "2026-02-20", "extra": float("nan")}),
        ("events", "a", {"start": "2026-02-20", "extra": ["x" * 300_000]}),
        ("events", "a", []),
        ("overrides", "e@2026-02-30", {"title": "x"}),
        ("overrides", "e", {"title": "x"}),
        ("overrides", "e@2026-12-08", {"tz": "Europe/Oslo"}),
        ("people", "p", {"name": "Ida", "color": "red"}),
        ("chores", "c", {"title": "Cat", "days": [7]}),
        ("chores", "c", {"title": "Cat", "stars": -1}),
        ("meals", "monday", {"title": "x"}),
        ("settings", "family", {"tz": "Mars/Base"}),
        ("settings", "other", {"tz": "UTC"}),
        ("items", "i", {"text": "Milk"}),
    ],
)
def test_junk_is_refused_and_leaves_nothing(store, coll, key, fields):
    rev = store.rev
    answers = store.apply(
        "x", [{"coll": coll, "key": key, "set": fields}, {"coll": "lists", "key": "l", "set": {"title": "A"}}]
    )
    assert "error" in answers[0] and answers[1]["rev"] == rev + 1
    assert store.changes_since(rev) == [("lists", "l")]


def test_junk_ops(store):
    bad = [
        None,
        5,
        {},
        {"id": "a b"},
        {"coll": "lists", "key": "l"},
        {"coll": "lists", "key": "l", "set": {"title": "x"}, "delete": True},
    ]
    bad += [
        {"coll": "lists", "key": "l", "set": {"title": "x"}, "base": "1"},
        {"coll": "lists", "key": [], "delete": True},
    ]
    bad += [
        {"coll": "lists", "key": "l", "set": {}, "split": "2026-12-28"},
        {"coll": ["x"], "key": "l", "delete": True},
    ]
    assert all("error" in a for a in store.apply("x", bad))


def test_edits_that_meet_make_a_whole_event(store):
    """All day against a time, a later end against another day: each gets what they named, and the event is whole."""
    base = ok(store, "events", "e", set={"title": "A", "start": "2026-12-28T10:00", "end": "2026-12-28T11:00"})
    ok(store, "events", "e", client="a", set={"all_day": True, "start": "2026-12-28", "end": "2026-12-29"}, base=base)
    ok(store, "events", "e", client="b", set={"start": "2026-12-28T12:00"}, base=base)
    e = store.get("events", "e")
    assert (e["start"], e["end"], e["all_day"], e["tz"]) == ("2026-12-28T12:00", "2026-12-29T00:00", False, OSLO)
    ok(store, "events", "f", set={"title": "A", "start": "2026-12-28T10:00", "end": "2026-12-28T11:00"})
    ok(store, "events", "f", client="a", set={"start": "2026-12-30T10:00", "end": "2026-12-30T11:00"})
    ok(store, "events", "f", client="b", set={"end": "2026-12-28T12:00"}, base=base)
    assert store.get("events", "f")["end"] == "2026-12-30T12:00"


# ---- series ----


def test_split(store):
    weekly(store)
    for d, title in (("2026-12-08", "Early"), ("2027-01-19", "Late")):
        ok(store, "overrides", f"e@{d}", set={"title": title})
    answer = do(store, "events", "e", split="2027-01-12", to="n", set={"start": "2027-01-12T18:00"})
    assert "error" not in answer
    old, new = store.get("events", "e"), store.get("events", "n")
    assert dates(store, "e")[-1] == "2027-01-05" and old["rrule"].endswith("UNTIL=20270111T225959Z")
    assert dates(store, "n")[0] == "2027-01-12" and len(dates(store, "n")) == 51
    assert (new["start"], new["end"], new["title"]) == ("2027-01-12T18:00", "2027-01-12T19:30", "Football")
    assert set(store.overrides("e")) == {"2026-12-08"} and set(store.overrides("n")) == {"2027-01-19"}


def test_split_counts_what_is_left(store):
    weekly(store, rrule="FREQ=WEEKLY;BYDAY=TU;COUNT=10")
    ok(store, "events", "e", split="2026-12-22", to="n", set={"title": "New"})
    assert (len(dates(store, "e")), len(dates(store, "n"))) == (3, 7)
    # The page sends the rule along, days moved but the count as it was.
    rule = {"start": "2027-01-06T17:00", "end": "2027-01-06T18:30", "rrule": "FREQ=WEEKLY;BYDAY=WE;COUNT=7"}
    ok(store, "events", "n", split="2027-01-05", to="m", set=rule)
    assert dates(store, "m") == [f"2027-{d}" for d in ("01-06", "01-13", "01-20", "01-27", "02-03")]


def test_split_that_only_ends(store):
    weekly(store)
    ok(store, "overrides", "e@2027-01-19", set={"title": "Late"})
    ok(store, "events", "e", split="2027-01-13", delete=True)
    assert dates(store, "e")[-1] == "2027-01-12" and store.overrides("e") == {}
    ok(store, "events", "e", split="2026-12-01", delete=True)
    assert store.get("events", "e") is None


def test_split_at_the_first_date_is_the_whole_event(store):
    weekly(store)
    base = ok(store, "overrides", "e@2026-12-08", set={"title": "Cup"})
    ok(store, "events", "e", split="2026-12-01", to="n", set={"title": "New"})
    assert store.get("events", "e") is None and len(store.all("events")) == 1
    assert set(store.overrides("n")) == {"2026-12-08"}
    ok(store, "events", "e", client="phone", set={"location": "Hall"}, base=base)  # did not know
    assert store.get("events", "e") is None and store.get("events", "n")["location"] == "Hall"


def test_an_edit_finds_its_date_after_a_split(store):
    base = weekly(store)
    ok(store, "events", "e", split="2027-01-12", to="n", set={"title": "New"})
    ok(store, "overrides", "e@2027-01-19", client="phone", set={"title": "Cup"}, base=base)
    assert store.overrides("n") == {"2027-01-19": {"title": "Cup"}}
    ok(store, "events", "e", client="phone", split="2027-02-02", to="m", set={"title": "Third"}, base=base)
    assert dates(store, "n")[-1] == "2027-01-26" and dates(store, "m")[0] == "2027-02-02"
    ok(store, "overrides", "e@2027-02-09", client="tv", set={"cancelled": True}, base=base)
    assert store.overrides("m") == {"2027-02-09": {"cancelled": True}}


def test_all_dates_said_from_one(store):
    weekly(store, rrule="FREQ=WEEKLY;BYDAY=TU;UNTIL=20270105T160000Z")
    ok(store, "overrides", "e@2026-12-08", set={"title": "Cup"})
    ok(store, "overrides", "e@2026-12-22", set={"start": "2026-12-22T20:00", "end": "2026-12-22T21:00"})
    ok(store, "overrides", "e@2026-12-29", set={"cancelled": True})
    # Tuesday the 15th becomes Thursday the 17th, an hour later and shorter.
    ok(store, "events", "e", occurrence="2026-12-15", set={"start": "2026-12-17T18:00", "end": "2026-12-17T19:00"})
    e = store.get("events", "e")
    assert (e["start"], e["end"]) == ("2026-12-03T18:00", "2026-12-03T19:00")
    assert dates(store, "e") == ["2026-12-03", "2026-12-10", "2026-12-17", "2026-12-24", "2026-12-31", "2027-01-07"]
    assert store.overrides("e") == {
        "2026-12-10": {"title": "Cup"},
        "2026-12-24": {"start": "2026-12-24T20:00", "end": "2026-12-24T21:00"},
        "2026-12-31": {"cancelled": True},
    }


def test_all_dates_a_day_later_every_day(store):
    """The new dates of the single changes are the old dates of others."""
    weekly(store, rrule="FREQ=DAILY;COUNT=5")
    for i in range(1, 4):
        ok(store, "overrides", f"e@2026-12-0{i}", set={"title": str(i)})
    ok(store, "events", "e", occurrence="2026-12-02", set={"start": "2026-12-03T17:00", "end": "2026-12-03T18:30"})
    assert store.overrides("e") == {f"2026-12-0{i + 1}": {"title": str(i)} for i in range(1, 4)}
    assert len(dates(store, "e")) == 5


def test_all_dates_said_from_one_that_was_changed(store):
    weekly(store)
    ok(store, "overrides", "e@2026-12-08", set={"title": "Cup", "start": "2026-12-08T19:00", "notes": "Bring water"})
    ok(store, "events", "e", occurrence="2026-12-08", set={"title": "Training", "start": "2026-12-08T20:00"})
    e = store.get("events", "e")
    assert (e["title"], e["start"], e["end"]) == ("Training", "2026-12-01T20:00", "2026-12-01T21:30")
    assert store.overrides("e") == {"2026-12-08": {"notes": "Bring water"}}


def test_all_dates_said_from_one_leave_nothing_of_its_times(store):
    """That it was all day belongs to them: left alone, it would make the date all day once the series is not."""
    ok(store, "events", "r", set={"title": "Trip", "start": "2026-01-31", "all_day": True, "rrule": "FREQ=MONTHLY"})
    ok(store, "overrides", "r@2026-03-31", set={"start": "2026-03-31", "end": "2026-04-03", "all_day": True})
    ok(store, "events", "r", occurrence="2026-03-31", set={"start": "2026-03-31", "end": "2026-04-03"})
    assert store.overrides("r") == {}


def test_all_dates_monthly_and_all_day(store):
    ok(store, "events", "r", set={"title": "Rent", "start": "2026-01-15", "rrule": "FREQ=MONTHLY;BYMONTHDAY=15"})
    ok(store, "overrides", "r@2026-05-15", set={"title": "Rent up"})
    ok(store, "events", "r", occurrence="2026-03-15", set={"start": "2026-03-17", "end": "2026-03-18"})
    assert dates(store, "r")[:3] == ["2026-01-17", "2026-02-17", "2026-03-17"]
    assert store.overrides("r") == {"2026-05-17": {"title": "Rent up"}}
    weekly(store)
    ok(
        store,
        "events",
        "e",
        occurrence="2026-12-08",
        set={"all_day": True, "start": "2026-12-09", "end": "2026-12-10", "tz": ""},
    )
    e = store.get("events", "e")
    assert (e["start"], e["end"], e["tz"], e["rrule"]) == ("2026-12-02", "2026-12-03", "", "FREQ=WEEKLY;BYDAY=WE")


def test_an_all_day_series_moves_with_a_date_that_ends_in_the_hour_that_comes_twice(store):
    """The series has no zone, and the times of its date are by the clocks of the home."""
    ok(store, "events", "s", set={"title": "Fair", "start": "2026-10-04", "rrule": "FREQ=WEEKLY;BYDAY=SU"})
    own = {"start": "2026-10-25T02:45", "end": "2026-10-25T02:15", "all_day": False, "second": ["end"]}
    ok(store, "overrides", "s@2026-10-25", set=own)
    ok(store, "events", "s", occurrence="2026-10-04", set={"start": "2026-10-05", "end": "2026-10-06"})
    moved = store.overrides("s")["2026-10-26"]
    assert (moved["start"], moved["end"], moved.get("second")) == ("2026-10-26T02:45", "2026-10-26T03:15", None)


@pytest.mark.parametrize("day", ["2027-10-29", "2028-04-28", "2028-10-31"])
def test_all_dates_of_a_rule_that_cannot_go_to_another_day(store, day):
    """The last weekday of the month, also when it is said of the first one: nothing of the edit is saved."""
    days = "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;UNTIL=20281031T225959Z"
    at = {"start": "2027-10-29T10:00", "end": "2027-10-29T11:00", "tz": "Europe/Oslo"}
    ok(store, "events", "e", set={"title": "Pay", "rrule": days, **at})
    was, before = store.get("events", "e"), store.rev
    to = date.fromisoformat(day) + timedelta(days=1)
    put = {"title": "Wages", "start": f"{to}T12:00", "end": f"{to}T13:00"}
    (r,) = store.apply("wall", [{"id": "q", "coll": "events", "key": "e", "occurrence": day, "set": put}])
    assert r["code"] == "day_fixed" and (store.get("events", "e"), store.rev) == (was, before)
    ok(store, "events", "e", occurrence=day, set={"title": "Wages", "start": f"{day}T12:00", "end": f"{day}T13:00"})
    now = store.get("events", "e")
    assert (now["title"], now["start"], now["rrule"]) == ("Wages", "2027-10-29T12:00", days)


@pytest.mark.parametrize(
    ("start", "rrule", "on", "to", "dates"),
    [
        ("2027-10-31", "MONTHLY;COUNT=4", "2028-01-31", "2028-01-30", ["10-30", "11-30", "12-30", "01-30", "03-30"]),
        ("2027-10-31", "MONTHLY;COUNT=3", "2028-01-31", "2028-02-01", ["11-01", "12-01", "01-01", "02-01"]),
        ("2027-10-31", "MONTHLY;UNTIL=20280131", "2028-01-31", "2028-02-02", ["11-02", "12-02", "01-02", "02-02"]),
        ("2027-12-30", "MONTHLY;BYMONTHDAY=28,29,30;BYSETPOS=-1;COUNT=3", "2028-02-29", "2028-02-27",
         ["12-27", "01-27", "02-27"]),
        ("2027-12-30", "MONTHLY;BYMONTHDAY=28,29,30;BYSETPOS=-1;COUNT=3", "2028-01-30", "2028-01-31",
         ["12-31", "01-31", "02-29"]),
        # Its first date is none of its rule, and stays in its month: the months are counted from there
        ("2029-01-01", "MONTHLY;INTERVAL=2;BYDAY=-1TH;COUNT=3", "2029-01-25", "2029-01-23",
         ["01-01", "01-23", "03-27"]),
    ],
)  # fmt: skip
def test_all_dates_to_another_day_of_the_month(store, start, rrule, on, to, dates):
    """The date that it was said of is always there, and the series ends in the month that it ended in."""
    ok(store, "events", "e", set={"title": "Pay", "start": start, "rrule": f"FREQ={rrule}"})
    ok(store, "events", "e", occurrence=on, set={"start": to})
    e = store.get("events", "e")
    found = recur.dates(e, date(2027, 1, 1), date(2040, 1, 1))
    assert [d.isoformat()[5:] for d in found] == dates
    assert date.fromisoformat(to) in found


def test_times_are_the_households_when_the_event_has_another_zone(store):
    fields = {"title": "Call", "start": "2026-12-01T18:30", "end": "2026-12-01T19:30", "tz": "America/New_York"}
    ok(store, "events", "e", set=fields | {"rrule": "FREQ=WEEKLY;BYDAY=TU"})  # 00:30 on Wednesday in Oslo
    ok(store, "overrides", "e@2026-12-08", tz=OSLO, set={"start": "2026-12-09T02:30", "end": "2026-12-09T03:00"})
    assert store.overrides("e")["2026-12-08"] == {"start": "2026-12-08T20:30", "end": "2026-12-08T21:00"}
    ok(
        store,
        "events",
        "e",
        tz=OSLO,
        occurrence="2026-12-15",
        set={"start": "2026-12-16T01:30", "end": "2026-12-16T02:30"},
    )
    e = store.get("events", "e")
    assert (e["start"], e["rrule"]) == ("2026-12-01T19:30", "FREQ=WEEKLY;BYDAY=TU")
    ok(
        store,
        "events",
        "e",
        tz=OSLO,
        split="2026-12-22",
        to="n",
        set={"start": "2026-12-24T01:30", "end": "2026-12-24T02:00"},
    )
    n = store.get("events", "n")
    assert (n["start"], n["end"], n["rrule"]) == ("2026-12-23T19:30", "2026-12-23T20:00", "FREQ=WEEKLY;BYDAY=WE")


def test_a_later_time_of_day_does_not_lose_the_last_date(store):
    weekly(store, rrule="FREQ=WEEKLY;UNTIL=20261222T160000Z")
    ok(store, "events", "e", set={"start": "2026-12-01T20:00", "end": "2026-12-01T21:00"})
    assert dates(store, "e")[-1] == "2026-12-22"


# ---- the whole ----


def random_op(rng, n):
    coll = rng.choice(["events"] * 5 + ["overrides"] * 4 + ["lists", "items", "items", "meals", "done", "chores"])
    day = f"2027-0{rng.randint(1, 3)}-{rng.randint(1, 28):02}"
    key = {
        "overrides": f"e{rng.randint(0, 5)}@{day}",
        "done": f"c{rng.randint(0, 2)}@{day}",
        "meals": day[:9] + "1",
    }.get(coll, f"{coll[0]}{rng.randint(0, 5)}")
    op = {
        "id": f"op{n}",
        "coll": coll,
        "key": key,
        "base": None if rng.random() < 0.1 else max(0, n - rng.randint(0, 40)),
    }
    x = rng.random()
    time_ = f"T{rng.randint(6, 20):02}:00"
    if x < 0.2:
        return op | {"delete": True}
    if coll == "events":
        if x < 0.35:
            return (
                op | {"split": day, "to": f"s{n}", "set": {"title": f"t{n}"}}
                if x < 0.3
                else op | {"split": day, "delete": True}
            )
        if x < 0.5:
            return op | {"occurrence": day, "set": {"start": day[:8] + "15" + time_, "title": f"t{n}"}}
    rules = ["", "FREQ=DAILY", "FREQ=WEEKLY", "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,TH", "FREQ=MONTHLY;COUNT=5"]
    choices = {
        "title": f"t{n}",
        "start": day + time_ if rng.random() < 0.8 else day,
        "rrule": rng.choice(rules),
        "end": day + "T21:00",
        "notes": rng.choice(["", f"n{n}"]),
        "all_day": rng.random() < 0.2,
        "cancelled": rng.random() < 0.8,
        "list": f"l{rng.randint(0, 5)}",
        "text": f"x{n}",
        "done": rng.random() < 0.5,
        "stars": rng.randint(0, 5),
        "shopping": [f"s{n}"],
    }
    fits = {
        "events": ["title", "start", "end", "rrule", "notes", "all_day"],
        "overrides": ["title", "start", "end", "cancelled", "all_day"],
        "lists": ["title"],
        "items": ["list", "text", "done"],
        "meals": ["title", "notes", "shopping"],
        "done": ["stars"],
        "chores": ["title", "stars"],
    }[coll]
    return op | {"set": {k: choices[k] for k in rng.sample(fits, rng.randint(1, len(fits)))}}


def state(s):
    """Everything, deleted records too, but not the clock."""
    out = {}
    for coll in s._data:
        for key, r in s._data[coll].items():
            times = {k: rev for k, (_, rev) in r.times.items()}
            out[coll, key] = (r.fields, times, r.rev, r.client, r.other, r.gone, r.created)
    return out


@pytest.mark.parametrize("seed", range(6))
def test_retries_and_reordering_end_in_the_servers_order(make, seed):
    """Several clients send batches; answers get lost, so batches come again, whole or in part, late and mixed. The
    result is that of each op once, in the order the server first saw them; also after opening the file again."""
    rng = random.Random(seed)
    s, order, seen, sent = make("a", clock=lambda: 1.8e9), [], set(), []
    answers = {}
    for n in range(0, 1500, 5):
        client = f"c{rng.randint(0, 3)}"
        batch = (client, [random_op(rng, n + i) for i in range(5)])
        sent.append(batch)
        todo = [batch] + [rng.choice(sent[-30:]) for _ in range(rng.choice([0, 0, 1, 2]))]
        rng.shuffle(todo)
        for client, ops in todo:
            ops = ops[: rng.randint(1, 5)] if rng.random() < 0.3 else ops
            for op, answer in zip(ops, s.apply(client, ops), strict=True):
                assert answers.setdefault(op["id"], answer) == answer
                if op["id"] not in seen:
                    seen.add(op["id"])
                    order.append((client, op))
    assert sum("error" not in a for a in answers.values()) > len(answers) * 0.5
    b = make("b", clock=lambda: 1.8e9)
    for client, op in order:
        b.apply(client, [op])
    assert state(b) == state(s) and b.rev == s.rev
    again = Store(s.path)
    assert state(again) == state(s) and again.rev == s.rev and again._under == {k: v for k, v in s._under.items() if v}
    again.close()
    check_whole(s)


def test_the_view_after_many_edits_is_that_of_a_new_one(make):
    """It works out only what changed; the windows it keeps must never lag."""
    rng, s = random.Random(3), make("v", clock=lambda: 1.8e9)
    view, windows = View(s, lambda: 1.8e9), [("2027-01-04", "2027-01-11"), ("2027-01-25", "2027-03-01")]
    windows = [tuple(map(recur.date.fromisoformat, w)) for w in windows]
    for n in range(400):
        if n % 97 == 50:
            tz = rng.choice([OSLO, "America/New_York"])
            ok(s, "settings", "family", set={"tz": tz})
        s.apply(f"c{n % 3}", [random_op(rng, 3 * n + i) for i in range(3)])
        w = rng.choice(windows)
        if n % 4 == 0:
            assert view.read(*w) == View(s, lambda: 1.8e9).read(*w)
    assert len(view.read(*windows[1])["events"]) > 5


def check_whole(s):
    for key, e in s.all("events").items():
        assert len(e["start"]) == len(e["end"]) == (10 if e["all_day"] else 16), e
        assert e["start"] < e["end"] or (not e["all_day"] and e["start"] == e["end"]), e
        assert bool(e["tz"]) != e["all_day"]
        shown = recur.Expanded(e, s.overrides(key), OSLO).window(recur.datetime(2027, 1, 1), recur.datetime(2027, 3, 1))
        assert all(o.start <= o.end for o in shown)
    live = s.all("lists")
    for i in s.all("items").values():
        assert i["list"] in live or s.record("lists", i["list"]) is None or s.record("lists", i["list"]).gone


@pytest.mark.parametrize("seed", range(4))
def test_no_edit_is_lost_to_a_delete(store, seed):
    """Whatever the order: when somebody edited without having seen the delete, or the delete without having seen the
    edit, the edit is there in the end."""
    rng = random.Random(seed)
    for i in range(150):
        key = f"e{i}"
        base = weekly(store, key)
        edit = ("phone", {"id": f"a{i}", "coll": "events", "key": key, "set": {"title": f"T{i}"}, "base": base})
        if rng.random() < 0.5:
            edit[1].update(coll="overrides", key=f"{key}@2026-12-15")
        delete = ("wall", {"id": f"b{i}", "coll": "events", "key": key, "delete": True, "base": base})
        both = [edit, delete, edit, delete]
        rng.shuffle(both)
        for client, op in both:
            store.apply(client, [op])
        where = store.get(edit[1]["coll"], edit[1]["key"])
        assert store.get("events", key) and where["title"] == f"T{i}"


def test_threads(store):
    def work(n):
        for i in range(60):
            store.apply(
                f"c{n}", [{"id": f"{n}-{i}", "coll": "lists", "key": f"l{i}", "set": {f"f{n}": i, "title": "x"}}]
            )

    threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(store.get("lists", f"l{i}") == {"title": "x"} | {f"f{n}": i for n in range(6)} for i in range(60))


def test_a_transaction_is_all_or_nothing(store):
    ok(store, "lists", "l", set={"title": "A"})
    before, rev = state(store), store.rev
    with pytest.raises(ZeroDivisionError), store.transaction() as db:
        db.execute("CREATE TABLE mine (x)")
        ok(store, "lists", "l", set={"title": "B"})
        ok(store, "lists", "m", set={"title": "C"})
        weekly(store)
        ok(store, "events", "e", split="2026-12-15", to="n", set={})
        assert store.get("lists", "l")["title"] == "B"
        _ = 1 / 0
    assert state(store) == before and store.rev == rev and store._splits == {}
    with pytest.raises(sqlite3.OperationalError), store.transaction() as db:
        db.execute("SELECT * FROM mine")
    ok(store, "lists", "l", set={"title": "D"})
    assert store.rev == rev + 1


def test_waiting(store):
    heard = []
    store.listen(lambda: heard.append(store.rev))
    threading.Timer(0.05, lambda: ok(store, "lists", "l", set={"title": "A"})).start()
    rev, began = store.rev, time.perf_counter()
    assert store.wait(rev, 5) == rev + 1 and time.perf_counter() - began < 2
    assert heard == [rev + 1]
    assert store.wait(rev + 1, 0.01) == rev + 1


def test_a_copy_every_day_for_a_week(make):
    now = [1_798_466_400.0]
    s = make("c", clock=lambda: now[0])
    for i in range(10):
        s.apply("x", [{"id": f"i{i}", "coll": "lists", "key": "l", "set": {"title": str(i)}}])
        s._backup.join()
        now[0] += 86_400
    copies = sorted((s.path.parent / "family-backups").iterdir())
    assert len(copies) == 7
    db = sqlite3.connect(copies[-1])
    assert json.loads(db.execute("SELECT fields FROM records").fetchone()[0]) == {"title": "9"}
    db.close()
    for i in range(11):  # an edit every third day
        now[0] += 3 * 86_400
        s.apply("x", [{"coll": "lists", "key": "l", "set": {"title": f"z{i}"}}])
    assert s._db.execute("SELECT count(*) FROM answers").fetchone() == (0,)


def test_quick_enough(make):
    s, rng = make("q"), random.Random(1)
    began = time.thread_time()  # not the time others take
    s.apply("c", [random_op(rng, n) for n in range(5000)])
    assert time.thread_time() - began < 5


def split_and_moved(s):
    """`e` gives its dates from 2026-12-15 to `late`, and is moved to that very date later."""
    weekly(s)
    ok(s, "events", "e", split="2026-12-15", to="late", set={"title": "Late"})
    ok(s, "events", "e", set={"start": "2026-12-15T17:00", "end": "2026-12-15T18:30", "rrule": ""})


def test_an_event_that_was_deleted_on_the_date_of_an_old_split_has_become_nothing(make, store):
    split_and_moved(store)
    base = store.rev
    ok(store, "events", "e", delete=True)
    assert store.heir("e") == "" and store.heir("late") == "late"
    ok(store, "events", "e", client="phone", base=base, set={"notes": "Cake"})
    assert store.get("events", "e")["notes"] == "Cake" and not store.get("events", "late").get("notes")


def test_a_split_from_the_first_date_is_remembered_as_such(make, store):
    weekly(store)
    ok(store, "events", "e", split="2026-12-01", to="new", set={"title": "New"})
    store.close()
    s = make()
    assert s.heir("e") == "new"
    ok(s, "events", "e", set={"notes": "Cake"})
    assert s.get("events", "new")["notes"] == "Cake" and s.get("events", "e") is None


def test_splits_from_before_it_was_written_down(make, store):
    weekly(store)
    ok(store, "events", "e", split="2026-12-01", to="new", set={"title": "New"})
    weekly(store, "other")
    ok(store, "events", "other", split="2026-12-15", to="later", set={"title": "Later"})
    ok(store, "events", "other", delete=True)
    with store.transaction() as db:
        db.execute("DROP TABLE became")
    store.close()
    s = make()
    assert (s.heir("e"), s.heir("other")) == ("new", "")


# -- a series that gave its later dates away, and has dates there of its own again


def daily(s, count=8, key="e"):
    when = {"start": "2027-08-24T17:00", "end": "2027-08-24T18:00"}
    ok(s, "events", key, set={"title": "Run", **when, "rrule": rule(count)})


def rule(count):
    return f"FREQ=DAILY;COUNT={count}"


@pytest.mark.parametrize(
    ("since", "to"), [("before", "n"), ("split", "n"), ("longer", ""), ("shorter", ""), (None, ""), ("own", "")]
)
@pytest.mark.parametrize("again", [False, True])
def test_an_old_split_is_followed_only_by_who_did_not_see_the_date_again(make, store, since, to, again):
    """`since`: what the phone had seen last. `own`: it was the phone that let the series run on. `again`: all of it was
    opened anew in between."""
    daily(store)
    seen = {"before": store.rev}
    ok(store, "events", "e", split="2027-08-27", to="n", set={"title": "Swim"})
    seen["split"] = seen["own"] = store.rev
    ok(store, "events", "e", client="phone" if since == "own" else "wall", set={"rrule": rule(6)})
    seen["longer"] = store.rev
    ok(store, "events", "e", set={"rrule": rule(3)})
    seen["shorter"] = store.rev
    if again:
        store.close()
        store = make()
    a = do(store, "overrides", "e@2027-08-27", client="phone", base=seen.get(since), set={"title": "Race"})
    assert ("error" in a) == (not to)
    assert ("n@2027-08-27" in store.all("overrides")) == bool(to)
    if not to:
        assert a["code"] == "no_date" and not store.all("overrides")


def test_a_phone_that_let_it_run_on_without_having_heard_of_the_split(store):
    """The date that it saw is the one that the split gave away, not the one that its own edit brought and that went."""
    daily(store)
    seen = store.rev
    ok(store, "events", "e", split="2027-08-27", to="n", set={"title": "Swim"})
    ok(store, "events", "e", client="phone", base=seen, set={"rrule": rule(9)})
    ok(store, "events", "e", set={"rrule": rule(3)})
    ok(store, "overrides", "e@2027-08-27", client="phone", base=seen, set={"title": "Race"})
    assert set(store.all("overrides")) == {"n@2027-08-27"}


def test_split_again_on_the_same_date(store):
    """Each of the three has had the 27th, and who speaks of it means the one that they saw."""
    daily(store)
    first = store.rev
    ok(store, "events", "e", split="2027-08-27", to="n", set={"title": "Swim"})
    ok(store, "events", "e", set={"rrule": rule(6)})
    second = store.rev
    ok(store, "events", "e", split="2027-08-27", to="m", set={"title": "Ride"})
    ok(store, "overrides", "e@2027-08-27", client="phone", base=first, set={"notes": "to n"})
    ok(store, "overrides", "e@2027-08-28", client="tablet", base=second, set={"notes": "to m"})
    assert store.all("overrides") == {"n@2027-08-27": {"notes": "to n"}, "m@2027-08-28": {"notes": "to m"}}


def test_splits_from_before_their_revision_was_known(make, store):
    daily(store)
    ok(store, "events", "e", split="2027-08-27", to="n", set={"title": "Swim"})
    daily(store, key="f")
    ok(store, "events", "f", split="2027-08-27", to="g", set={"title": "Swim"})
    ok(store, "events", "f", set={"rrule": rule(6)})
    with store.transaction() as db:
        db.execute("DROP TABLE splits")
        db.execute(
            "CREATE TABLE splits (event TEXT NOT NULL, day TEXT NOT NULL, dest TEXT NOT NULL,"
            " PRIMARY KEY (event, day)) WITHOUT ROWID"
        )
        db.execute("INSERT INTO splits VALUES ('e', '2027-08-27', 'n'), ('f', '2027-08-27', 'g')")
    store.close()
    s = make()
    ok(s, "overrides", "e@2027-08-28", set={"notes": "Cake"})
    assert s.get("overrides", "n@2027-08-28") == {"notes": "Cake"}
    base = s.rev
    ok(s, "events", "f", set={"rrule": rule(3)})
    assert "error" in do(s, "overrides", "f@2027-08-28", client="phone", base=base, set={"notes": "Cake"})
    s.close()
    assert make()._splits == {"e": {("2027-08-27", 0): "n"}, "f": {("2027-08-27", 0): "g"}}


def test_a_split_that_is_taken_back_leaves_no_trace(store):
    daily(store)
    ok(store, "events", "e", split="2027-08-27", to="n", set={"title": "Swim"})
    before = [copy.deepcopy(x) for x in (store._splits, store._back, store._split_by)]
    with pytest.raises(ZeroDivisionError), store.transaction():
        ok(store, "events", "e", set={"rrule": rule(6)})
        ok(store, "events", "e", split="2027-08-28", to="m", set={"title": "Ride"})
        raise ZeroDivisionError
    assert [store._splits, store._back, store._split_by] == before


@pytest.mark.parametrize("seed", range(150))
def test_an_edit_never_goes_to_an_event_that_nobody_spoke_of(tmp_path, seed):
    """Each date of each series is followed through all splits. An edit by someone who has not looked for a while goes
    to an event that had that very date, or to none."""
    rng, n = random.Random(seed), 0
    s = Store(tmp_path / "family.sqlite3", durable=False)
    days = [f"2027-08-{d}" for d in range(24, 32)]
    daily(s)

    def has():
        return {(k, d) for k, e in s.all("events").items() for d in days if recur.occurs_on(e, date.fromisoformat(d))}

    def there():
        return {x: held[x] for x in has()}

    # The events that each date has belonged to. One that its series no longer has sleeps there, and is the same date
    # when the series runs on again
    held = {(k, d): [k] for k, d in has()}
    seen = [(s.rev, there())]
    for _ in range(14):
        key = rng.choice(sorted(s.all("events")))
        e, day = s.get("events", key), rng.choice(sorted(d for k, d in has() if k == key))
        if rng.random() < 0.45:
            n += 1
            ok(s, "events", key, split=day, to=f"n{n}", set={"title": f"n{n}"})
            for d in days:
                if d >= day and (path := held.pop((key, d), None)):
                    path.append(f"n{n}")  # the same list: who saw it before finds it
                    held[f"n{n}", d] = path
        else:
            start = date.fromisoformat(e["start"][:10])
            ok(s, "events", key, set={"rrule": rule(rng.randint(1, max(1, (date(2027, 8, 31) - start).days + 1)))})
        for k, d in has():
            held.setdefault((k, d), [k])
        seen.append((s.rev, there()))
        if rng.random() < 0.5:
            continue
        base, then = rng.choice(seen)
        if not then:
            continue
        k, d = rng.choice(sorted(then))
        text = f"{rng.random()}"
        do(s, "overrides", f"{k}@{d}", client=f"phone{rng.random()}", base=base, set={"notes": text})
        got = [x[:-11] for x, o in s.all("overrides").items() if o.get("notes") == text]
        path = then[k, d]
        due = [x for x in path[path.index(k) :] if (x, d) in has()]
        assert got == due[:1], (k, d, base, path, due)
        if got:
            ok(s, "overrides", f"{got[0]}@{d}", delete=True)
    s.close()


def test_what_reads_the_same_is_no_news(store):
    """Phones send all of a form. The sync asks when a field was last changed, to see who spoke last."""
    event = {"title": "F\u00eate", "start": "2027-01-04T10:00"}
    ok(store, "events", "a", set=event)
    before = store.field_times("events", "a")
    ok(store, "events", "a", set={"title": "Fe\u0302te", "location": "", "notes": "at home"})
    after = store.field_times("events", "a")
    assert after.get("location") == before.get("location") and after["title"] == before["title"] and after["notes"]


def test_a_name_is_no_edit_of_a_time_in_the_night_the_clocks_go_back(store):
    """02:00 comes twice and this is the second; 03:30 comes once. A new name used to say of the end that it is the
    second too, and that went over another end from a calendar."""
    night = {"start": "2027-10-31T02:00", "end": "2027-10-31T03:30", "all_day": False, "tz": "Europe/Oslo"}
    ok(store, "events", "n", set={"title": "Party", "second": ["start"], **night})
    before = store.field_rev("events", "n", ("start", "end", "second"))
    ok(store, "events", "n", client="phone", set={"title": "Ball"})
    assert (store.get("events", "n")["second"], store.get("events", "n")["title"]) == (["start"], "Ball")
    assert store.field_rev("events", "n", ("start", "end", "second")) == before
    ok(store, "events", "n", client="phone", set={"end": "2027-10-31T02:30"})
    assert store.get("events", "n")["second"] == ["start", "end"]


@pytest.mark.parametrize(
    ("home", "said"), [("Asia/Tokyo", "2027-03-28T12:45"), ("Europe/Oslo", "2027-03-28T05:45")], ids=["away", "home"]
)
def test_an_end_is_when_it_was_said_though_the_start_is_in_the_hour_that_is_skipped(store, home, said):
    """02:15 is 03:15 that night, and the end goes along with it: what is said of the end alone is the very time."""
    night = {"start": "2027-03-28T02:15", "end": "2027-03-28T04:15", "all_day": False, "tz": "Europe/Oslo"}
    ok(store, "events", "n", set={"title": "Party", **night})
    ok(store, "settings", "family", set={"tz": home})
    ok(store, "events", "n", tz=home, set={"end": said})
    e = store.get("events", "n")
    assert (e["start"], e["end"]) == ("2027-03-28T02:15", "2027-03-28T04:45")
    shown = recur.Expanded(e, {}, home).once.end
    assert recur.show(shown, False) == said


@pytest.mark.parametrize("rule", ["", "FREQ=DAILY;COUNT=3"], ids=["once", "series"])
def test_an_end_that_is_skipped_is_named_as_it_was_shown(store, rule):
    """02:00 is 03:00 that night. Somebody saves the page with that, for a new title: the times are as they were."""
    night = {"start": "2027-03-28T01:00", "end": "2027-03-28T02:00", "all_day": False, "tz": "Europe/Oslo"}
    ok(store, "events", "n", set={"title": "Party", "rrule": rule, **night})
    before = store.field_rev("events", "n", ("start", "end"))
    shown = {"start": "2027-03-28T01:00", "end": "2027-03-28T03:00", "all_day": False}
    ok(store, "events", "n", tz="Europe/Oslo", set={"title": "Ball", **shown})
    e = store.get("events", "n")
    assert (e["title"], e["start"], e["end"]) == ("Ball", night["start"], night["end"])
    assert store.field_rev("events", "n", ("start", "end")) == before
